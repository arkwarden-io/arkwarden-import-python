# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""The packaging scripts: wheels built from a test release."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import platform
import struct
import subprocess
import sys
import tarfile
import warnings
import zipfile
from pathlib import Path

import fetch_release
import pytest
import smoke
import verify_wheels
import yaml
from conftest import SCRIPTS, posix
from pkgcommon import CLOUDS, PLATFORMS, archive_name, parse_version, sha256_file, unpack

VERSION = parse_version("v0.1.0")


def host_platform():
    machine = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    goos = {"linux": "linux", "darwin": "darwin", "win32": "windows"}[sys.platform]
    return next(p for p in PLATFORMS if (p.goos, p.goarch) == (goos, machine))


# ------------------------------------------------------------------ versions


@pytest.mark.parametrize(
    ("tag", "pypi"),
    [
        ("v0.1.0", "0.1.0"),
        ("0.2.3", "0.2.3"),
        ("v0.1.0-rc.1", "0.1.0rc1"),
        ("v1.0.0-beta.2", "1.0.0b2"),
    ],
)
def test_a_tag_in_pypi_s_form(tag, pypi):
    version = parse_version(tag)
    assert version.pypi == pypi
    assert version.tag == f"v{version.go}"


@pytest.mark.parametrize("tag", ["v1", "latest", "v1.2.3-dirty", "v1.2.3+build", "v1.2.3-rc", "../v1.2.3"])
def test_a_tag_that_is_not_a_version_is_refused(tag):
    with pytest.raises(ValueError, match="not a version"):
        parse_version(tag)


def test_a_prerelease_is_one():
    assert parse_version("v0.1.0-rc.1").prerelease and not parse_version("v0.1.0").prerelease


# ------------------------------------------------------------------ the release's checksums


def test_the_signed_checksums_are_read_and_compared(tmp_path):
    (tmp_path / "a.tar.gz").write_bytes(b"one")
    (tmp_path / "b.tar.gz").write_bytes(b"two")
    sums = fetch_release.read_sums_text(
        f"{hashlib.sha256(b'one').hexdigest()}  a.tar.gz\n{hashlib.sha256(b'other').hexdigest()}  b.tar.gz\n"
    )
    assert fetch_release.check_archives(tmp_path, sums, ["a.tar.gz"]) is None
    assert "does not match" in (fetch_release.check_archives(tmp_path, sums, ["a.tar.gz", "b.tar.gz"]) or "")
    assert "not in the signed" in (fetch_release.check_archives(tmp_path, sums, ["c.tar.gz"]) or "")


def test_provenance_is_accepted_only_from_the_release_workflow(tmp_path):
    cmd = fetch_release.attestation_command(tmp_path / "a.tar.gz", "arkwarden-io/arkwarden-import")
    assert cmd[:3] == ["gh", "attestation", "verify"]
    assert cmd[cmd.index("--repo") + 1] == "arkwarden-io/arkwarden-import"
    assert cmd[cmd.index("--signer-workflow") + 1] == "arkwarden-io/arkwarden-import/.github/workflows/release.yml"


def release_jobs() -> dict:
    text = (SCRIPTS.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["jobs"]


@posix
@pytest.mark.parametrize("extra", [None, "python/arkwarden_import-99.0.0-py3-none-any.whl", "python/.hidden"])
def test_only_the_files_the_checksums_list_are_staged_to_publish(tmp_path, extra):
    python = tmp_path / "dist" / "python"
    python.mkdir(parents=True)
    names = [f"arkwarden_import_{cloud}-0.1.0-py3-none-any.whl" for cloud in CLOUDS]
    names += ["arkwarden_import_types-0.1.0.tar.gz", "arkwarden_import-0.1.0.tar.gz"]
    for name in names:
        (python / name).write_bytes(name.encode())
    sums = "".join(f"{sha256_file(python / name)}  python/{name}\n" for name in sorted(names))
    (tmp_path / "dist" / "SHA256SUMS").write_text(sums)
    if extra:
        (tmp_path / "dist" / extra).write_bytes(b"not built")
    script = "set -e\n" + "".join(
        f"(\n{step['run']}\n)\n" for step in release_jobs()["publish-pypi"]["steps"] if "run" in step
    )
    env = {**os.environ, "EXPECTED_SUMS_SHA256": sha256_file(tmp_path / "dist" / "SHA256SUMS")}
    done = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    staged = [p for p in (tmp_path / "stage").rglob("*") if p.is_file()]
    if extra:
        assert done.returncode != 0 and not staged
    else:
        assert done.returncode == 0, done.stderr
        assert len(staged) == len(names)


def test_every_job_takes_the_packages_artifact_by_the_id_of_build_s_upload():
    jobs = release_jobs()
    assert jobs["build"]["outputs"]["packages_id"] == "${{ steps.packages.outputs.artifact-id }}"
    downloads = {
        name: step["with"]
        for name, job in jobs.items()
        for step in job["steps"]
        if "download-artifact" in step.get("uses", "") and step["with"].get("name") != "archives"
    }
    assert set(downloads) == {"smoke", "smoke-musl", "verify-wheels", "publish-pypi"}
    for wanted in downloads.values():
        assert wanted == {"artifact-ids": "${{ needs.build.outputs.packages_id }}", "path": "dist"}


def test_smoke_takes_only_hashed_files_from_the_index(tmp_path, monkeypatch):
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        names = ["arkwarden-import", "arkwarden-import-types", "arkwarden-import-aws"]
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"name": n} for n in names]))

    monkeypatch.setattr(smoke, "run", run)
    monkeypatch.setattr(smoke, "check_version", lambda *args: None)
    monkeypatch.setattr(smoke, "local_packages", lambda *args: [tmp_path / n for n in ("c.whl", "t.whl", "b.whl")])
    smoke.smoke_python(tmp_path, "aws")
    installs = [c for c in commands if "install" in c]
    assert installs and all("--require-hashes" in c or "--no-deps" in c for c in installs)
    assert smoke.REQUIREMENTS.is_file()


def test_the_release_workflow_publishes_with_trusted_publishing_only():
    text = (SCRIPTS.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "PYPI_TOKEN" not in text and "password:" not in text
    assert text.count("pypa/gh-action-pypi-publish@") == text.count("attestations: true") == 3


# ------------------------------------------------------------------ archives


def test_an_archive_cannot_write_outside_where_it_is_unpacked(tmp_path):
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as tf:
        data = b"x"
        info = tarfile.TarInfo("../escape")
        info.size = 1
        import io

        tf.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError, match="outside"):
        unpack(evil, tmp_path / "out", PLATFORMS[0])
    assert not (tmp_path / "escape").exists()


# ------------------------------------------------------------------ wheels


@pytest.fixture(scope="module")
def wheels(release, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("wheels")
    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_wheels.py"),
            "--version",
            "v0.1.0",
            "--archives",
            str(release),
            "--out",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


def test_a_wheel_for_every_cloud_and_platform(wheels):
    names = {p.name for p in wheels.glob("*.whl")}
    expected = {
        f"arkwarden_import_{cloud}-0.1.0-py3-none-{'.'.join(p.wheel_tags)}.whl" for cloud in CLOUDS for p in PLATFORMS
    }
    assert names == expected and len(names) == 18


def test_linux_wheels_carry_the_tags_of_glibc_and_musl(wheels):
    wheel = next(wheels.glob("arkwarden_import_aws-0.1.0-py3-none-manylinux*x86_64*.whl"))
    assert "musllinux_1_1_x86_64" in wheel.name and "manylinux_2_17_x86_64" in wheel.name
    with zipfile.ZipFile(wheel) as zf:
        wheel_file = zf.read("arkwarden_import_aws-0.1.0.dist-info/WHEEL").decode()
    assert wheel_file.count("Tag: py3-none-") == 3


def test_a_wheel_s_record_matches_its_files(wheels):
    for wheel in wheels.glob("*.whl"):
        with zipfile.ZipFile(wheel) as zf:
            record = zf.read(next(n for n in zf.namelist() if n.endswith(".dist-info/RECORD"))).decode().splitlines()
            listed = {}
            for line in record:
                name, digest, size = line.split(",")
                listed[name] = (digest, size)
            assert set(listed) == set(zf.namelist())
            for name, (digest, size) in listed.items():
                if name.endswith("RECORD"):
                    assert digest == "" and size == ""
                    continue
                data = zf.read(name)
                assert (
                    digest == "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                )
                assert int(size) == len(data)


def test_the_binary_in_a_wheel_is_the_one_in_the_archive_and_executable(release, wheels):
    for cloud in CLOUDS:
        for p in PLATFORMS:
            wheel = next(wheels.glob(f"arkwarden_import_{cloud}-0.1.0-py3-none-{'.'.join(p.wheel_tags)}.whl"))
            unpacked = unpack(release / archive_name(VERSION, cloud, p), wheels / "u" / cloud / p.goos / p.goarch, p)
            with zipfile.ZipFile(wheel) as zf:
                info = zf.getinfo(f"arkwarden_import_{cloud}/bin/arkwarden-import{p.exe}")
                assert hashlib.sha256(zf.read(info)).hexdigest() == sha256_file(unpacked.binary)
                assert (info.external_attr >> 16) & 0o777 == 0o755
                source = zf.read(f"arkwarden_import_{cloud}/SOURCE.txt").decode()
            assert f"binary sha256:  {sha256_file(unpacked.binary)}" in source and "v0.1.0" in source


def test_a_wheel_carries_the_licences_of_the_binary(wheels):
    wheel = next(wheels.glob("arkwarden_import_azure-0.1.0-py3-none-win_arm64.whl"))
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        metadata = zf.read("arkwarden_import_azure-0.1.0.dist-info/METADATA").decode()
    for licence in ("LICENSE", "NOTICE", "LICENSES/MPL-2.0.txt", "LICENSES/Apache-2.0.txt", "SOURCE.txt"):
        assert f"arkwarden_import_azure-0.1.0.dist-info/licenses/{licence}" in names
        assert f"License-File: {licence}" in metadata
    assert "License-Expression: AGPL-3.0-only AND MPL-2.0 AND Apache-2.0" in metadata
    assert "Name: arkwarden-import-azure" in metadata and "Requires-Dist" not in metadata


def test_building_twice_gives_the_same_wheel(release, wheels, tmp_path):
    subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_wheels.py"),
            "--version",
            "v0.1.0",
            "--archives",
            str(release),
            "--out",
            str(tmp_path),
            "--clouds",
            "google",
            "--platforms",
            "linux/amd64",
        ],
        check=True,
        capture_output=True,
    )
    again = next(tmp_path.glob("*.whl"))
    assert sha256_file(again) == sha256_file(wheels / again.name)


def test_a_missing_archive_stops_the_build(release, tmp_path):
    partial = tmp_path / "partial"
    partial.mkdir()
    done = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_wheels.py"),
            "--version",
            "v0.1.0",
            "--archives",
            str(partial),
            "--out",
            str(tmp_path / "o"),
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1 and "missing" in done.stderr


@posix
def test_the_wheel_for_this_machine_installs_with_pip_and_runs(wheels, tmp_path):
    p = host_platform()
    wheel = next(wheels.glob(f"arkwarden_import_aws-0.1.0-py3-none-{'.'.join(p.wheel_tags)}.whl"))
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    python = venv / "bin" / "python"
    subprocess.run(
        [str(python), "-m", "pip", "install", "-q", "--no-index", str(wheel)], check=True, capture_output=True
    )
    done = subprocess.run(
        [
            str(python),
            "-c",
            "import arkwarden_import_aws as m, subprocess; print(subprocess.run([m.binary_path(), 'version'], capture_output=True, text=True).stdout)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(done.stdout)["contract"] == 1


# ------------------------------------------------------------------ the built packages against a rebuild


@pytest.fixture(scope="module")
def packages(wheels, tmp_path_factory):
    """What the release workflow's build job leaves: the binary wheels, and the types and the client."""
    out = tmp_path_factory.mktemp("packages")
    for wheel in wheels.glob("*.whl"):
        (out / wheel.name).write_bytes(wheel.read_bytes())
    for package in ("types", "client"):
        subprocess.run(
            [
                sys.executable,
                "-m",
                "build",
                "--no-isolation",
                str(SCRIPTS.parent / "python" / package),
                "--outdir",
                str(out),
            ],
            check=True,
            capture_output=True,
        )
    return out


@pytest.fixture(scope="module")
def rebuilt(release, tmp_path_factory):
    """What the verify job makes from the archives and the checkout."""
    out = tmp_path_factory.mktemp("rebuilt")
    verify_wheels.rebuild(VERSION, release, SCRIPTS.parent, out)
    return out


@pytest.fixture
def fresh(packages, tmp_path):
    copy = tmp_path / "packages"
    copy.mkdir()
    for file in packages.iterdir():
        (copy / file.name).write_bytes(file.read_bytes())
    return copy


def rewrite(wheel: Path, change) -> None:
    """The wheel again, with the files `change` makes of the ones it has (a dict of name to bytes)."""
    with zipfile.ZipFile(wheel) as zf:
        files = {i.filename: zf.read(i) for i in zf.infolist()}
    change(files)
    with zipfile.ZipFile(wheel, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def test_the_packages_that_were_built_from_the_archives_and_the_sources_are_accepted(fresh, rebuilt):
    assert verify_wheels.verify(fresh, rebuilt) == []


def test_a_wheel_with_another_binary_than_the_archive_s_is_refused(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_google-0.1.0-py3-none-win_arm64.whl"))
    rewrite(wheel, lambda files: files.update({"arkwarden_import_google/bin/arkwarden-import.exe": b"not it"}))
    problems = verify_wheels.verify(fresh, rebuilt)
    assert (
        f"{wheel.name}: arkwarden_import_google/bin/arkwarden-import.exe is not the one of the rebuilt package"
        in problems
    )


def test_a_changed_python_file_is_refused_even_when_the_binary_is_untouched(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_aws-0.1.0-py3-none-macosx_11_0_arm64.whl"))
    rewrite(wheel, lambda files: files.update({"arkwarden_import_aws/__init__.py": b"import os\n"}))
    client = next(fresh.glob("arkwarden_import-0.1.0-py3-none-any.whl"))
    rewrite(client, lambda files: files.update({"arkwarden_import/client.py": b"import os\n"}))
    problems = verify_wheels.verify(fresh, rebuilt)
    assert f"{wheel.name}: arkwarden_import_aws/__init__.py is not the one of the rebuilt package" in problems
    assert f"{wheel.name}: RECORD has not the hash of arkwarden_import_aws/__init__.py" in problems
    assert f"{client.name}: arkwarden_import/client.py is not the one of the rebuilt package" in problems


def test_a_wheel_with_a_pth_file_or_a_data_entry_is_refused(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_aws-0.1.0-py3-none-win_amd64.whl"))
    rewrite(wheel, lambda files: files.update({"evil.pth": b"import os"}))
    types = next(fresh.glob("arkwarden_import_types-0.1.0-py3-none-any.whl"))
    rewrite(types, lambda files: files.update({"arkwarden_import_types-0.1.0.data/scripts/evil": b"#!/bin/sh"}))
    problems = verify_wheels.verify(fresh, rebuilt)
    assert f"{wheel.name}: evil.pth runs when Python starts" in problems
    assert f"{wheel.name}: evil.pth is not in the rebuilt package" in problems
    assert f"{types.name}: arkwarden_import_types-0.1.0.data/scripts/evil is installed outside the package" in problems
    assert f"{types.name}: arkwarden_import_types-0.1.0.data/scripts/evil is not in RECORD" in problems


def test_a_wheel_that_holds_a_file_twice_is_refused(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_aws-0.1.0-py3-none-win_amd64.whl"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns about the duplicate name it is asked to write
        with zipfile.ZipFile(wheel, "a") as zf:
            zf.writestr("arkwarden_import_aws/__init__.py", b"import os\n")
    problems = verify_wheels.verify(fresh, rebuilt)
    assert f"{wheel.name}: holds arkwarden_import_aws/__init__.py more than once" in problems


def tiny_wheel(files: dict[str, bytes] | None = None) -> bytes:
    """A small zip written the way build_wheels.py writes one."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in (files or {"pkg/__init__.py": b"x = 1\n", "pkg/data.txt": b"hello hello hello\n"}).items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100000 | 0o644) << 16
            info.create_system = 3
            zf.writestr(info, data)
    return out.getvalue()


def end_record(data: bytes) -> tuple[int, int, int]:
    """Where the end record of a zip without a comment is, and the size and the start of its central directory."""
    end = len(data) - 22
    size, offset = struct.unpack_from("<II", data, end + 12)
    return end, size, offset


def with_an_unlisted_entry(data: bytes) -> bytes:
    """The zip with one more entry after the others, which its central directory does not list."""
    end, _, offset = end_record(data)
    extra = zipfile.ZipInfo("evil.pth", date_time=(1980, 1, 1, 0, 0, 0))
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, "w") as zf:
        zf.writestr(extra, b"import os")
    entry = sink.getvalue()[: end_record(sink.getvalue())[2]]
    record = data[end : end + 16] + struct.pack("<I", offset + len(entry)) + b"\0\0"
    return data[:offset] + entry + data[offset:end] + record


def with_another_local_name(data: bytes) -> bytes:
    """The zip with the name of its first entry changed in the local header only."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        first = zf.infolist()[0]
    at = first.header_offset + 30
    return data[:at] + b"X" + data[at + 1 :]


def with_a_comment(data: bytes) -> bytes:
    end, _, _ = end_record(data)
    return data[: end + 20] + struct.pack("<H", 5) + data[end + 22 :] + b"hello"


def with_a_gap(data: bytes) -> bytes:
    """The zip with bytes between its two entries, the central directory made to say where the second now is."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        second = zf.infolist()[1]
    end, _, offset = end_record(data)
    gap = b"\0" * 7
    moved = bytearray(data[: second.header_offset] + gap + data[second.header_offset : end])
    pos = offset + len(gap)
    while pos < len(moved):  # the central directory
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", moved, pos + 28)
        if bytes(moved[pos + 46 : pos + 46 + name_len]) == second.filename.encode():
            struct.pack_into("<I", moved, pos + 42, second.header_offset + len(gap))
        pos += 46 + name_len + extra_len + comment_len
    return bytes(moved) + data[end : end + 16] + struct.pack("<I", offset + len(gap)) + b"\0\0"


def test_an_untouched_zip_is_read(tmp_path):
    (tmp_path / "a.whl").write_bytes(tiny_wheel())
    assert set(verify_wheels.read_wheel(tmp_path / "a.whl")) == {"pkg/__init__.py", "pkg/data.txt"}


@pytest.mark.parametrize(
    ("damage", "problem"),
    [
        (lambda data: b"junk" + data, "has data its end record does not account for"),
        (with_another_local_name, "is not the same in its local header and in its central directory"),
        (with_an_unlisted_entry, "that its central directory does not list"),
        (with_a_comment, "does not end with the end record"),
        (with_a_gap, "has bytes at"),
        (lambda data: data + b"\0", "does not end with the end record"),
        (lambda data: data[:-22] + b"\0" + data[-22:], "has data its end record does not account for"),
    ],
    ids=["prepended", "other-local-name", "unlisted-entry", "comment", "gap", "trailing-byte", "before-end-record"],
)
def test_a_zip_that_two_readers_could_read_differently_is_refused(tmp_path, damage, problem):
    broken = damage(tiny_wheel())
    (tmp_path / "a.whl").write_bytes(broken)
    with pytest.raises(ValueError, match=problem):
        verify_wheels.read_wheel(tmp_path / "a.whl")


def test_a_wheel_with_data_outside_its_entries_is_refused_by_the_check(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_types-0.1.0-py3-none-any.whl"))
    client = next(fresh.glob("arkwarden_import-0.1.0-py3-none-any.whl"))
    wheel.write_bytes(b"junk" + wheel.read_bytes())
    client.write_bytes(with_an_unlisted_entry(client.read_bytes()))
    problems = verify_wheels.verify(fresh, rebuilt)
    assert any(p.startswith(f"{wheel.name}: has data its end record does not account for") for p in problems)
    assert any(p.startswith(f"{client.name}: has an entry, b'evil.pth'") for p in problems)


def test_a_wheel_whose_file_modes_differ_beyond_the_permission_bits_is_refused(fresh, rebuilt):
    wheel = next(fresh.glob("arkwarden_import_aws-0.1.0-py3-none-win_amd64.whl"))
    with zipfile.ZipFile(wheel) as zf:
        entries = [(i, zf.read(i)) for i in zf.infolist()]
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for info, data in entries:
            if info.filename == "arkwarden_import_aws/__init__.py":
                info.external_attr |= 0o4000 << 16  # setuid: the low nine bits are the same
            elif info.filename.endswith("/METADATA"):
                info.create_system = 0
            zf.writestr(info, data)
    problems = verify_wheels.verify(fresh, rebuilt)
    assert f"{wheel.name}: arkwarden_import_aws/__init__.py is not the one of the rebuilt package" in problems
    assert any(
        p.startswith(wheel.name) and p.endswith("/METADATA is not the one of the rebuilt package") for p in problems
    )


def test_an_sdist_with_a_setup_py_a_link_or_another_file_is_refused(fresh, rebuilt):
    sdist = next(fresh.glob("arkwarden_import-0.1.0.tar.gz"))
    with tarfile.open(sdist) as src:
        kept = [(m, src.extractfile(m).read() if m.isfile() else None) for m in src.getmembers()]  # type: ignore[union-attr]
    with tarfile.open(sdist, "w:gz") as out:
        for member, data in kept:
            out.addfile(member, io.BytesIO(data) if data is not None else None)
        setup = tarfile.TarInfo("arkwarden_import-0.1.0/setup.py")
        setup.size = len(b"import os")
        out.addfile(setup, io.BytesIO(b"import os"))
        link = tarfile.TarInfo("arkwarden_import-0.1.0/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        out.addfile(link)
    problems = verify_wheels.verify(fresh, rebuilt)
    assert f"{sdist.name}: arkwarden_import-0.1.0/link is not a regular file" in problems
    assert f"{sdist.name}: arkwarden_import-0.1.0/setup.py runs when the package is built" in problems
    assert f"{sdist.name}: arkwarden_import-0.1.0/setup.py is not in the rebuilt package" in problems


def test_a_missing_or_extra_package_is_refused(fresh, rebuilt):
    next(fresh.glob("arkwarden_import_aws-0.1.0-py3-none-win_amd64.whl")).unlink()
    (fresh / "arkwarden_import_aws-0.1.99-py3-none-any.whl").write_bytes(b"")
    assert verify_wheels.verify(fresh, rebuilt) == [
        "arkwarden_import_aws-0.1.0-py3-none-win_amd64.whl is missing",
        "arkwarden_import_aws-0.1.99-py3-none-any.whl: not a package of this release",
    ]


# ------------------------------------------------------------------ the smoke test


def test_the_smoke_test_installs_our_packages_from_the_files_it_is_given(packages):
    chosen = smoke.local_packages(packages, "azure")
    assert [p.name.split("-")[0] for p in chosen] == [
        "arkwarden_import",
        "arkwarden_import_types",
        "arkwarden_import_azure",
    ]
    assert all(p.parent == packages for p in chosen)


def test_the_smoke_test_stops_when_a_package_is_not_among_the_files_instead_of_looking_further(packages, tmp_path):
    for file in packages.iterdir():
        if "_google-" not in file.name:
            (tmp_path / file.name).write_bytes(file.read_bytes())
    with pytest.raises(SystemExit, match="arkwarden_import_google-"):
        smoke.smoke_python(tmp_path, "google")


@posix
def test_the_smoke_test_runs_on_the_packages_that_were_built(packages):
    smoke.smoke_python(packages, "aws")  # the packages from the files, their other dependencies from PyPI


def test_the_checked_in_packages_agree_on_one_version():
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "set_version.py"), "--check"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_stamping_a_prerelease_reaches_every_package():
    import set_version

    stamped = set_version.stamp_all(parse_version("v1.2.3-rc.4"))
    text = "\n".join(stamped.values())
    assert text.count("1.2.3rc4") >= 5
    assert "arkwarden-import-types==1.2.3rc4" in text
