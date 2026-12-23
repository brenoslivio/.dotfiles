using System.Collections.Concurrent;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using MediaBrowser.Common.Api;
using MediaBrowser.Common.Configuration;
using MediaBrowser.Controller.Entities;
using MediaBrowser.Controller.Entities.Audio;
using MediaBrowser.Controller.Library;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Mvc;

namespace MediaReleases;

[ApiController, ResponseCache(NoStore = true, Location = ResponseCacheLocation.None)]
public sealed class AlbumSharesController(ILibraryManager library, IApplicationPaths paths) : ControllerBase
{
    // Only administrators can create grants. Never expose Jellyfin tokens, item IDs
    // or filesystem paths to guests. A grant freezes the original ordered track IDs.
    private sealed record Grant(Guid Album, Guid[] Tracks, long Expires, bool Stream, bool Download,
        string? PasswordHash, byte[] KeyHash, string Ticket);

    public sealed record Options(Guid Album, int Hours, bool Stream, bool Download, string? Password);
    public sealed record Login(string? Key, string? Password);

    private static readonly PasswordHasher<Grant> Hasher = new();
    private static readonly ConcurrentDictionary<Guid, long> RetryAfter = new();
    private static readonly SemaphoreSlim ZipSlots = new(2);
    private static readonly Dictionary<string, string> AudioTypes = new(StringComparer.OrdinalIgnoreCase)
    {
        [".flac"] = "audio/flac", [".mp3"] = "audio/mpeg", [".m4a"] = "audio/mp4",
        [".ogg"] = "audio/ogg", [".opus"] = "audio/ogg", [".wav"] = "audio/wav",
        [".aac"] = "audio/aac", [".alac"] = "audio/mp4"
    };
    private static string? MusicRoot => Environment.GetEnvironmentVariable("MEDIA_MUSIC_ROOT");
    private string Folder => Path.Combine(paths.DataPath, "album-shares");
    private string Manifest(Guid id) => Path.Combine(Folder, $"{id:N}.json");
    private static long Now => DateTimeOffset.UtcNow.ToUnixTimeSeconds();
    private static string Secret() => Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
    private static byte[] Hash(string text) => SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(text));

    private void Remove(Guid id)
    {
        System.IO.File.Delete(Manifest(id));
        RetryAfter.TryRemove(id, out _);
    }

    private Grant? Read(Guid id)
    {
        if (MusicRoot == null || !System.IO.File.Exists(Manifest(id))) return null;
        try
        {
            var grant = JsonSerializer.Deserialize<Grant>(System.IO.File.ReadAllBytes(Manifest(id)));
            if (grant?.Expires > Now) return grant;
            Remove(id);
        }
        catch (FileNotFoundException) { } // Revoked concurrently.
        return null;
    }

    private IEnumerable<(Guid Id, Grant Grant)> Active()
    {
        if (!Directory.Exists(Folder)) yield break;
        foreach (var path in Directory.EnumerateFiles(Folder, "*.json"))
            if (Guid.TryParseExact(Path.GetFileNameWithoutExtension(path), "N", out var id) && Read(id) is { } grant)
                yield return (id, grant);
    }

    private Audio[] Tracks(Guid album) => library.GetItemList(new InternalItemsQuery { AlbumIds = [album], Recursive = true })
        .OfType<Audio>().OrderBy(t => t.ParentIndexNumber ?? 1).ThenBy(t => t.IndexNumber)
        .ThenBy(t => t.Name).ToArray();

    private static bool Allowed(Audio t) => MusicRoot is { } root && !string.IsNullOrEmpty(t.Path)
        && t.Path.StartsWith(root + "/", StringComparison.Ordinal) && AudioTypes.ContainsKey(Path.GetExtension(t.Path))
        && System.IO.File.Exists(t.Path);

    [Authorize(Policy = Policies.RequiresElevation), HttpPost("MediaReleases/album-shares")]
    public IActionResult Create(Options options)
    {
        if (MusicRoot == null || library.GetItemById(options.Album) is not MusicAlbum)
            return NotFound(new { error = "Select a library album." });
        if (options.Hours is not (1 or 24 or 72 or 168) || !(options.Stream || options.Download)
            || options.Password is { Length: > 0 and < 8 or > 128 })
            return BadRequest(new { error = "Choose a duration, at least one permission and an optional 8–128 character password." });
        var tracks = Tracks(options.Album);
        if (tracks.Length == 0 || !tracks.All(Allowed))
            return Conflict(new { error = "Every track must be a supported local music file." });
        if (Active().Count() >= 100) return Conflict(new { error = "Revoke an existing link first." });
        var id = Guid.NewGuid();
        var key = Secret();
        var grant = new Grant(options.Album, tracks.Select(t => t.Id).ToArray(), Now + options.Hours * 3600,
            options.Stream, options.Download, null, Hash(key), Secret());
        if (!string.IsNullOrEmpty(options.Password))
            grant = grant with { PasswordHash = Hasher.HashPassword(grant, options.Password) };
        Directory.CreateDirectory(Folder, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        var file = Manifest(id);
        System.IO.File.WriteAllBytes(file + ".tmp", JsonSerializer.SerializeToUtf8Bytes(grant));
        System.IO.File.Move(file + ".tmp", file);
        // Fragments stay out of HTTP requests, access logs and link previews.
        return Ok(new { id, link = $"/share/album/{id:N}#{key}", expires = grant.Expires });
    }

    [Authorize(Policy = Policies.RequiresElevation), HttpGet("MediaReleases/album-shares")]
    public IActionResult List() => Ok(new { links = Active().Select(pair => new
    {
        id = pair.Id, name = library.GetItemById(pair.Grant.Album)?.Name ?? "Removed album",
        expires = pair.Grant.Expires, stream = pair.Grant.Stream, download = pair.Grant.Download,
        locked = pair.Grant.PasswordHash != null
    }).OrderBy(row => row.expires).ToArray() });

    [Authorize(Policy = Policies.RequiresElevation), HttpPost("MediaReleases/album-shares/{id:guid}/revoke")]
    public IActionResult Revoke(Guid id)
    {
        if (Read(id) == null) return NotFound();
        Remove(id);
        return Ok(new { revoked = true });
    }

    [AllowAnonymous, HttpGet("share/album/{id:guid}")]
    public IActionResult Page(Guid id)
    {
        var nonce = Secret();
        Response.Headers.ContentSecurityPolicy = $"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'";
        Response.Headers["Referrer-Policy"] = "no-referrer";
        Response.Headers["X-Robots-Tag"] = "noindex, nofollow, noarchive";
        using var page = new StreamReader(typeof(AlbumSharesController).Assembly.GetManifestResourceStream("MediaReleases.album.html")!);
        return Content(page.ReadToEnd().Replace("{{nonce}}", nonce), "text/html; charset=utf-8");
    }

    private bool HasTicket(Grant grant) => Request.Cookies["album-ticket"] is { Length: 64 } ticket
        && CryptographicOperations.FixedTimeEquals(Hash(ticket), Hash(grant.Ticket));

    [AllowAnonymous, HttpPost("share/album/{id:guid}/open"), RequestSizeLimit(2048)]
    public IActionResult Open(Guid id, Login login)
    {
        var grant = Read(id);
        if (grant == null) return NotFound();
        if (!HasTicket(grant))
        {
            if (login.Key is not { Length: 64 } || !CryptographicOperations.FixedTimeEquals(Hash(login.Key), grant.KeyHash))
                return NotFound();
            if (grant.PasswordHash != null)
            {
                if (login.Password is not { Length: >= 8 and <= 128 }) return StatusCode(403);
                lock (RetryAfter)
                {
                    if (RetryAfter.GetValueOrDefault(id) > Now) return StatusCode(429);
                    RetryAfter[id] = Now + 2;
                }
                if (Hasher.VerifyHashedPassword(grant, grant.PasswordHash, login.Password) == PasswordVerificationResult.Failed)
                    return StatusCode(403);
                RetryAfter.TryRemove(id, out _);
            }
        }
        if (library.GetItemById(grant.Album) is not MusicAlbum album) return NotFound();
        var tracks = Resolve(grant);
        if (tracks == null) return NotFound();
        Response.Cookies.Append("album-ticket", grant.Ticket, new CookieOptions
        {
            Path = $"/share/album/{id:N}/", Secure = true, HttpOnly = true, SameSite = SameSiteMode.Strict,
            Expires = DateTimeOffset.FromUnixTimeSeconds(grant.Expires)
        });
        return Ok(new
        {
            name = album.Name, artist = album.AlbumArtist, year = album.ProductionYear, expires = grant.Expires,
            stream = grant.Stream, download = grant.Download, cover = album.PrimaryImagePath != null,
            tracks = tracks.Select(t => new { name = t.Name, artist = string.Join(", ", t.Artists),
                disc = t.ParentIndexNumber ?? 1, number = t.IndexNumber, seconds = t.RunTimeTicks / TimeSpan.TicksPerSecond,
                format = Path.GetExtension(t.Path).TrimStart('.').ToUpperInvariant() }).ToArray()
        });
    }

    private Audio[]? Resolve(Grant grant)
    {
        var album = Tracks(grant.Album).ToDictionary(t => t.Id);
        if (!grant.Tracks.All(id => album.TryGetValue(id, out var t) && Allowed(t))) return null;
        return grant.Tracks.Select(id => album[id]).ToArray();
    }

    // Check the actual opened Linux file, including symlinks in parent directories.
    private static FileStream? OpenFile(string path)
    {
        try
        {
            var file = System.IO.File.OpenRead(path);
            if (new FileInfo($"/proc/self/fd/{file.SafeFileHandle.DangerousGetHandle()}").LinkTarget == path)
                return file;
            file.Dispose();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return null;
    }

    private static string SafeName(string name)
    {
        var clean = Regex.Replace(name, @"[\\/:*?""<>|\p{C}]", "_").Trim(' ', '.');
        return clean[..Math.Min(clean.Length, 72)];
    }

    private static string Filename(Audio t, int index) =>
        $"{index + 1:D2} - {SafeName(t.Name)}{Path.GetExtension(t.Path).ToLowerInvariant()}";

    [AllowAnonymous, HttpGet("share/album/{id:guid}/cover")]
    public IActionResult Cover(Guid id)
    {
        var grant = Read(id);
        if (grant == null || !HasTicket(grant) || library.GetItemById(grant.Album) is not MusicAlbum album
            || album.PrimaryImagePath is not { } path) return NotFound();
        if (!path.StartsWith(MusicRoot + "/", StringComparison.Ordinal) &&
            !path.StartsWith(paths.ProgramDataPath + "/metadata/", StringComparison.Ordinal)) return NotFound();
        var type = Path.GetExtension(path).ToLowerInvariant() switch
        {
            ".jpg" or ".jpeg" => "image/jpeg", ".png" => "image/png", ".webp" => "image/webp", _ => null
        };
        return type != null && OpenFile(path) is { } file ? File(file, type) : NotFound();
    }

    [AllowAnonymous, HttpGet("share/album/{id:guid}/{mode:regex(^(play|download)$)}/{index:int}")]
    public IActionResult Track(Guid id, string mode, int index)
    {
        var grant = Read(id);
        if (grant == null || !HasTicket(grant) || mode is not ("play" or "download")
            || (mode == "play" ? !grant.Stream : !grant.Download)
            || index < 0 || index >= grant.Tracks.Length || Resolve(grant) is not { } tracks) return NotFound();
        var track = tracks[index];
        if (OpenFile(track.Path) is not { } file) return NotFound();
        return File(file, AudioTypes[Path.GetExtension(track.Path)], mode == "download" ? Filename(track, index) : null,
            enableRangeProcessing: true);
    }

    [AllowAnonymous, HttpGet("share/album/{id:guid}/album.zip")]
    public async Task<IActionResult> Zip(Guid id, CancellationToken cancel)
    {
        var grant = Read(id);
        if (grant == null || !grant.Download || !HasTicket(grant) || Resolve(grant) is not { } tracks
            || library.GetItemById(grant.Album) is not MusicAlbum album) return NotFound();
        if (!await ZipSlots.WaitAsync(0, cancel)) return StatusCode(429);
        try
        {
            Response.ContentType = "application/zip";
            var disposition = new Microsoft.Net.Http.Headers.ContentDispositionHeaderValue("attachment");
            disposition.SetHttpFileName(SafeName(album.Name) + ".zip");
            Response.GetTypedHeaders().ContentDisposition = disposition;
            // ZipArchive writes small entry descriptors synchronously, even with
            // OpenAsync. Use the response pipe since Kestrel forbids sync body I/O.
            await using var zip = new ZipArchive(Response.BodyWriter.AsStream(leaveOpen: true), ZipArchiveMode.Create, leaveOpen: true);
            for (var i = 0; i < tracks.Length; i++)
            {
                if (Read(id) == null) { HttpContext.Abort(); break; }
                await using var input = OpenFile(tracks[i].Path);
                if (input == null) { HttpContext.Abort(); break; }
                var entry = zip.CreateEntry(Filename(tracks[i], i), CompressionLevel.NoCompression);
                await using var output = await entry.OpenAsync(cancel);
                await input.CopyToAsync(output, cancel);
            }
            return new EmptyResult();
        }
        finally { ZipSlots.Release(); }
    }
}
