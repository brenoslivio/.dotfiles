"""Sparse Nix binary cache. PRs only export encrypted data. Main signs and publishes."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import time

import update
from cache_receive import NAME, GIB

CONFIG = Path(__file__).resolve().parents[1] / "config"
HOSTS = ("ahimsa", "ahimsa-vps")


def output(*args):
    return sp.check_output(args, text=True).strip()


def note(message):
    print(message, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            print(message, file=summary)


def roots(host, attr):
    targets = [f"nixosConfigurations.{host}.config.system.build.toplevel"]
    if host == "ahimsa":
        targets.append("homeConfigurations.brenoslivio.activationPackage")
    return [output("nix", "eval", "--raw", "--no-update-lock-file",
                   f"{os.environ['DOTFILES_FLAKE']}#{target}.{attr}") for target in targets]


def path_file(folder, path):
    return folder / (Path(path).name[:32] + ".narinfo")


def export(folder, paths):
    """Use native Nix serialization. Satisfy nix copy's reference checks locally
    with temporary metadata for dependencies already served by cache.nixos.org."""
    info = json.loads(output("nix", "path-info", "--json", "-r", *paths))
    wanted = {p for p, v in info.items() if not v.get("ca")
              and not any(s.startswith("cache.nixos.org-1:") for s in v.get("signatures", []))}
    if not wanted:
        return
    refs = {ref for p in wanted for ref in info[p]["references"]} - wanted
    for ref in refs:
        path_file(folder, ref).write_text(
            f"StorePath: {ref}\nURL: nar/unused\nNarHash: {info[ref]['narHash']}\n"
            f"NarSize: {info[ref]['narSize']}\n")
    sp.run(["nix", "copy", "--no-recursive", "--stdin", "--to", folder.as_uri() + "?compression=zstd"],
           input="\n".join(sorted(wanted)) + "\n", text=True, check=True)
    for ref in refs:
        path_file(folder, ref).unlink()
    note(f"Cache export selected {len(wanted)} of {len(info)} paths.")


def pack(folder, host, destination):
    export(folder, roots(host, "outPath"))
    with sp.Popen(["age", "-R", CONFIG / "nix-cache.age", "-o", destination], stdin=sp.PIPE) as age:
        with age.stdin, tarfile.open(fileobj=age.stdin, mode="w|") as tar:
            for p in folder.rglob("*"):
                name = str(p.relative_to(folder))
                if NAME.fullmatch(name):
                    tar.add(p, arcname=name, recursive=False)
        if age.wait():
            raise ValueError("Encryption failed")
    note(f"Encrypted {host} cache artifact: {destination.stat().st_size / 2**20:.1f} MiB.")


class CacheEntry(tarfile.TarInfo):
    @classmethod
    def fromtarfile(cls, tar):
        # TarFile.next otherwise treats a malformed header after an entry as EOF.
        try:
            return super().fromtarfile(tar)
        except tarfile.InvalidHeaderError as error:
            raise ValueError("Invalid cache archive header") from error


def unpack(stream, folder):
    total = 0
    (folder / 'nar').mkdir()
    with tarfile.open(fileobj=stream, mode="r|", tarinfo=CacheEntry) as tar:
        for i, entry in enumerate(tar):
            total += entry.size
            if (i >= 8000 or total > 6 * GIB or not entry.isfile() or entry.size <= 0
                    or not NAME.fullmatch(entry.name) or entry.sparse is not None):
                raise ValueError("Unexpected cache archive entry")
            with (folder / entry.name).open("xb") as dest:
                shutil.copyfileobj(tar.extractfile(entry), dest)
        # Iteration consumed the first zero block. Read the second and the exact
        # record padding emitted by pack() through tarfile's read-ahead buffer.
        padding = -(tar.offset + 2 * tarfile.BLOCKSIZE) % tarfile.RECORDSIZE
        remaining = tarfile.BLOCKSIZE + padding
        if tar.fileobj.read(remaining + 1) != bytes(remaining):
            raise ValueError("Invalid cache archive padding or trailing data")


def derivation_paths(drvs):
    # Derive eligible outputs from the trusted exact main tree. A synthetic PR
    # merge commit generally has different version-dependent top-level paths.
    dependencies = output("nix-store", "-qR", *drvs).splitlines()
    derivations = [p for p in dependencies if p.endswith(".drv")]
    paths = set(dependencies)
    for start in range(0, len(derivations), 500):
        paths.update(output("nix-store", "-q", "--outputs", *derivations[start:start+500]).splitlines())
    return paths


def validate(folder, allowed):
    files = {}
    paths = []
    for meta in folder.glob("*.narinfo"):
        if meta.stat().st_size > 2**20:
            raise ValueError("Oversized metadata")
        fields = {}
        for line in meta.read_text().splitlines():
            key, value = line.split(": ", 1)
            if key in fields or key not in {"StorePath", "URL", "Compression", "FileHash", "FileSize",
                                           "NarHash", "NarSize", "References", "Deriver", "Sig"}:
                raise ValueError("Unexpected metadata field")
            fields[key] = value
        path, url = fields["StorePath"], fields["URL"]
        if (not update.STORE_PATH.fullmatch(path) or path_file(folder, path) != meta
                or not NAME.fullmatch(url) or not url.startswith("nar/")
                or fields["Compression"] != "zstd"
                or fields["FileHash"] != "sha256:" + Path(url).name.split(".")[0]
                or int(fields["FileSize"]) != (folder / url).stat().st_size
                or not 0 < int(fields["NarSize"]) <= 8 * GIB):
            raise ValueError("Malformed cache metadata")
        if path not in allowed or path.endswith(".drv"):
            continue
        if any("/nix/store/" + r not in allowed for r in fields.get("References", "").split()):
            continue
        files[meta.name] = meta
        files[url] = folder / url
        paths.append(path)
    return paths, files


def publish(folder, allowed, keys):
    paths, files = validate(folder, allowed)
    if not paths:
        note("No matching outputs to publish.")
        return
    (folder / "nix-cache-info").write_text("StoreDir: /nix/store\n")
    def nix(*command):
        sp.run(["nix", "store", *command, "--store", folder.as_uri(), "--stdin"],
               text=True, input="\n".join(paths) + "\n", check=True)
    nix("verify", "--no-trust")
    nix("sign", "-k", keys / "signing")
    nix("verify", "--no-contents", "--sigs-needed", "1", "--trusted-public-keys",
        (CONFIG / "nix-cache.pub").read_text().strip())
    sizes = {name: p.stat().st_size for name, p in files.items()}
    address = (CONFIG / "vps-known-hosts").read_text().split()[0]
    with sp.Popen(["ssh", "-T", "-i", keys / "upload", "-o", "IdentitiesOnly=yes",
                   "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                   "-o", f"UserKnownHostsFile={CONFIG / 'vps-known-hosts'}", "cache-upload@" + address],
                  stdin=sp.PIPE, stdout=sp.PIPE) as proc:
        with proc.stdin:
            proc.stdin.write((json.dumps(sizes) + "\n").encode())
            proc.stdin.flush()
            missing = json.loads(proc.stdout.readline(2**20))
            if not isinstance(missing, list) or not set(missing) <= files.keys() or len(set(missing)) != len(missing):
                raise ValueError("Invalid upload response")
            for name in missing:
                with files[name].open("rb") as f:
                    shutil.copyfileobj(f, proc.stdin, 1024**2)
        if proc.wait():
            raise ValueError("Cache publication failed")
    sent = sum(sizes[n] for n in missing)
    note(f"Published {len(paths)} signed paths. Uploaded {sent / 2**20:.1f} MiB, reused {len(files)-len(missing)} files.")


def eligible(pr, sha):
    return (pr["merged_at"] and pr["merge_commit_sha"] == sha and pr["base"]["ref"] == "main"
            and pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == update.REPOSITORY
            and (pr["user"]["id"] == 26483295 or
                 (pr["user"]["id"] == 359705493 and pr["head"]["ref"] == "automation/flake-update")))


def merged_run(sha):
    prs = [p for p in update.api_json(f"commits/{sha}/pulls") if eligible(p, sha)]
    if len(prs) != 1:
        return None
    pr = prs[0]
    head = pr["head"]["sha"]
    runs = update.api_json("actions/workflows/ci.yml/runs", event="pull_request", head_sha=head,
                           status="success", per_page=10)["workflow_runs"]
    for run in runs:
        if (run["path"] != ".github/workflows/ci.yml" or run["event"] != "pull_request"
                or run["conclusion"] != "success" or run["head_sha"] != head
                or run["head_repository"]["full_name"] != update.REPOSITORY
                or run["actor"]["id"] not in (26483295, 359705493)):
            continue
        jobs = update.pages(f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", "jobs")
        for host in HOSTS:
            update.validate_jobs(jobs, host)
        return run, pr["number"]


def promote(keys, sha, tmp):
    match = merged_run(sha)
    if not match:
        note("No eligible merged PR. Continuing with ordinary builds.")
        return
    run, number = match
    artifacts = update.pages(f"actions/runs/{run['id']}/artifacts", "artifacts")
    for host in HOSTS:
        prefix = f"cache-{host}-{run['run_attempt']}-{number}-"
        candidates = [a for a in artifacts if a["name"].startswith(prefix) and not a["expired"]]
        if len(candidates) != 1:
            continue
        artifact = candidates[0]
        revision = artifact["name"][len(prefix):]
        if not re.fullmatch("[0-9a-f]{40}", revision) or artifact["size_in_bytes"] > 6 * GIB:
            continue
        tested = update.api_json(f"git/commits/{revision}")
        if (tested["tree"]["sha"] != output("git", "rev-parse", sha + "^{tree}")
                or len(tested["parents"]) != 2 or tested["parents"][1]["sha"] != run["head_sha"]):
            continue
        sp.run(["gh", "run", "download", str(run["id"]), "-n", artifact["name"], "-D", tmp], check=True)
        folder = tmp / host
        folder.mkdir()
        with sp.Popen(["age", "-d", "-i", keys / "age", tmp / f"{host}.age"], stdout=sp.PIPE) as proc:
            with proc.stdout:
                unpack(proc.stdout, folder)
            if proc.wait():
                raise ValueError("Invalid encrypted archive")
        publish(folder, derivation_paths(roots(host, "drvPath")), keys)


def main():
    action = sys.argv[1]
    sha = os.environ["GITHUB_SHA"]
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        if action == "pack":
            host = sys.argv[2]
            pack(tmp, host, Path(os.environ["RUNNER_TEMP"]) / f"{host}.age")
        else:
            if (os.environ["GITHUB_EVENT_NAME"] != "push" or os.environ["GITHUB_REF"] != "refs/heads/main"
                    or os.environ["GITHUB_REPOSITORY"] != update.REPOSITORY
                    or output("git", "rev-parse", "HEAD") != sha):
                raise ValueError("Only the exact main push can publish")
            keys = tmp / "keys"
            keys.mkdir()
            for key in ["signing", "upload"] + (["age"] if action == "promote" else []):
                dest = keys / key
                dest.touch(mode=0o600)
                dest.write_text(os.environ.pop(f"NIX_CACHE_{key.upper()}_KEY").strip() + "\n")
            if action == "promote":
                promote(keys, sha, tmp)
            elif action == "publish":
                paths = roots(sys.argv[2], "outPath")
                export(tmp, paths)
                publish(tmp, set(output("nix-store", "-qR", *paths).splitlines()), keys)
            else:
                raise ValueError("Unknown cache operation")
    note(f"Cache {action} took {time.monotonic()-start:.1f} seconds.")


if __name__ == "__main__":
    main()
