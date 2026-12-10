"""Archil sandbox & persistent disk orchestration with a local fallback backend.

Showcases Archil's core agent infrastructure:
  1. Persistent Archil Disks (POSIX storage outliving sandboxes + S3 object API)
  2. Firecracker Persistent Sandboxes with mounted Archil disks
  3. Millisecond copy-on-write Sandbox Forking (`sandbox.fork()`) for parallel star sweeps
  4. Dynamic Sandbox Egress Firewall (`SandboxNetwork` / `update_network`) for untrusted code
  5. Pause & Resume (`sandbox.pause()` / `sandbox.resume()`) for zero-cost overnight hibernation
  6. Serverless Execution (`disk.exec()`) & Parallel Grep (`disk.grep()`)
  7. Exposed Sandbox Ports (`sandbox.expose_port()`) for live Mission Control
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import archil
from archil import (
    Archil,
    ArchilApiError,
    ArchilError,
    SandboxEgressPolicy,
    SandboxMountSpec,
    SandboxNetwork,
)

# Hosts needed to fetch real NASA TESS light curves and install Python astronomy packages
TESS_DATA_ALLOWLIST: list[str] = [
    "mast.stsci.edu",
    "archive.stsci.edu",
    "*.stsci.edu",
    "exofop.ipac.caltech.edu",
    "exoplanetarchive.ipac.caltech.edu",
    "pypi.org",
    "files.pythonhosted.org",
    "*.debian.org",
    "*.ubuntu.com",
]

MOUNT_PATH = "/mnt/observatory"


@dataclass
class CommandOutput:
    stdout: str
    stderr: str
    exit_code: int


@dataclass
class SandboxHandle:
    sandbox_id: str
    name: str
    role: str
    status: str = "running"
    parent_id: str | None = None
    firewall_mode: str = "default"
    exposed_url: str | None = None
    _raw: Any = field(default=None, repr=False)


class ObservatoryBackend(Protocol):
    """Interface shared by ArchilObservatoryBackend and LocalObservatoryBackend."""

    backend_name: str
    disk_id: str
    disk_name: str
    region: str
    mount_path: str

    def ensure_disk(self, name: str) -> str: ...
    def put_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None: ...
    def get_bytes(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def list_keys(self, prefix: str = "") -> list[str]: ...
    def share_url(self, key: str, expires_in: int = 3600) -> str | None: ...
    def grep_disk(self, directory: str, pattern: str) -> list[dict[str, Any]]: ...
    def serverless_exec(self, command: str) -> CommandOutput: ...

    def create_base_sandbox(
        self,
        name: str,
        *,
        base_image: str = "python:3.12-slim",
        vcpu_count: int = 2,
        mem_size_mib: int = 2048,
        allow_network_hosts: list[str] | None = None,
    ) -> SandboxHandle: ...

    def exec_in_sandbox(
        self, handle: SandboxHandle, command: str, *, cwd: str | None = None, timeout: int = 300
    ) -> CommandOutput: ...

    def lockdown_network(self, handle: SandboxHandle, allow_hosts: list[str] | None = None) -> str: ...
    def stop_sandbox(self, handle: SandboxHandle) -> SandboxHandle: ...
    def start_sandbox(self, handle: SandboxHandle) -> SandboxHandle: ...
    def pause_sandbox(self, handle: SandboxHandle) -> SandboxHandle: ...
    def resume_sandbox(self, handle: SandboxHandle) -> SandboxHandle: ...
    def fork_sandbox(
        self, parent: SandboxHandle, name: str, *, role: str = "worker", labels: dict[str, str] | None = None
    ) -> SandboxHandle: ...
    def expose_port(self, handle: SandboxHandle, port: int) -> str | None: ...
    def run_background(self, handle: SandboxHandle, command: str, *, cwd: str | None = None) -> None: ...
    def delete_sandbox(self, handle: SandboxHandle) -> None: ...
    def close(self) -> None: ...


class ArchilObservatoryBackend:
    """Production backend powered by the Archil Python SDK."""

    backend_name = "archil"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        region: str | None = None,
        disk_name: str = "starsift-observatory",
    ) -> None:
        self.api_key = api_key or os.environ.get("ARCHIL_API_KEY", "")
        self.region = region or os.environ.get("ARCHIL_REGION", "aws-us-east-1")
        if not self.api_key:
            raise ValueError(
                "ARCHIL_API_KEY is not set. Export ARCHIL_API_KEY='key-...' or run with --local."
            )
        self.disk_name = disk_name
        self.disk_id = ""
        self.mount_path = MOUNT_PATH
        self._client = Archil(api_key=self.api_key, region=self.region, timeout=60)
        self._disk: archil.Disk | None = None

    def ensure_disk(self, name: str | None = None) -> str:
        target_name = name or self.disk_name
        self.disk_name = target_name
        existing = self._client.disks.list(name=target_name)
        for d in existing:
            if getattr(d, "name", None) == target_name:
                self._disk = d
                self.disk_id = d.id
                return self.disk_id
        created = self._client.disks.create(name=target_name)
        disk = created.disk
        disk.wait_until_ready()
        self._disk = disk
        self.disk_id = disk.id
        return self.disk_id

    @property
    def disk(self) -> archil.Disk:
        if self._disk is None:
            self.ensure_disk()
        assert self._disk is not None
        return self._disk

    def put_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None:
        self.disk.put_object(key.lstrip("/"), data, content_type=content_type)

    def get_bytes(self, key: str) -> bytes:
        return self.disk.get_object(key.lstrip("/"))

    def exists(self, key: str) -> bool:
        return self.disk.object_exists(key.lstrip("/"))

    def list_keys(self, prefix: str = "") -> list[str]:
        res = self.disk.list_objects(prefix=prefix.lstrip("/") or None, recursive=True)
        return [obj.key for obj in res.objects]

    def share_url(self, key: str, expires_in: int = 3600) -> str | None:
        try:
            share = self.disk.share(key.lstrip("/"), expires_in=expires_in)
            return getattr(share, "url", None)
        except ArchilError:
            return None

    def grep_disk(self, directory: str, pattern: str) -> list[dict[str, Any]]:
        result = self.disk.grep(
            directory=directory.lstrip("/") or ".",
            pattern=pattern,
            recursive=True,
            ignore_case=True,
            max_results=200,
        )
        matches: list[dict[str, Any]] = []
        for m in getattr(result, "matches", []):
            matches.append(
                {
                    "path": getattr(m, "file", None) or getattr(m, "path", ""),
                    "line_number": getattr(m, "line", None) or getattr(m, "line_number", 0),
                    "line": (getattr(m, "text", None) or "").strip()[:240],
                }
            )
        return matches

    def serverless_exec(self, command: str) -> CommandOutput:
        # Archil serverless disk.exec always mounts the disk at /mnt/archil
        cmd = command.replace(MOUNT_PATH, "/mnt/archil")
        res = self.disk.exec(cmd)
        return CommandOutput(
            stdout=getattr(res, "stdout", "") or "",
            stderr=getattr(res, "stderr", "") or "",
            exit_code=int(getattr(res, "exit_code", 0)),
        )

    def create_base_sandbox(
        self,
        name: str,
        *,
        base_image: str = "python:3.12-slim",
        vcpu_count: int = 2,
        mem_size_mib: int = 2048,
        allow_network_hosts: list[str] | None = None,
    ) -> SandboxHandle:
        mounts = [SandboxMountSpec(disk=self.disk.id, path=self.mount_path)]
        network: SandboxNetwork | None = None
        firewall_mode = "unrestricted"

        if allow_network_hosts is not None:
            network = SandboxNetwork(
                egress=SandboxEgressPolicy(default="deny", allow=list(allow_network_hosts))
            )
            firewall_mode = f"custom-allowlist({len(allow_network_hosts)})"

        try:
            sb = self._client.sandboxes.create(
                name=name,
                base_image=base_image,
                vcpu_count=vcpu_count,
                mem_size_mib=mem_size_mib,
                mounts=mounts,
                network=network,
                labels={"app": "starsift", "role": "base"},
                wait=True,
            )
        except ArchilApiError as exc:
            # Free plan uses Archil's managed allowlist and rejects custom egress policies with 403
            if exc.status == 403 and "sandbox_network_plan_required" in str(exc):
                sb = self._client.sandboxes.create(
                    name=name,
                    base_image=base_image,
                    vcpu_count=vcpu_count,
                    mem_size_mib=mem_size_mib,
                    mounts=mounts,
                    labels={"app": "starsift", "role": "base"},
                    wait=True,
                )
                firewall_mode = "managed-free-allowlist"
            else:
                raise

        return SandboxHandle(
            sandbox_id=sb.id,
            name=name,
            role="base",
            status=str(getattr(sb, "status", "running")),
            firewall_mode=firewall_mode,
            _raw=sb,
        )

    def exec_in_sandbox(
        self, handle: SandboxHandle, command: str, *, cwd: str | None = None, timeout: int = 300
    ) -> CommandOutput:
        sb = handle._raw
        res = sb.exec(command, cwd=cwd, timeout_seconds=timeout)
        return CommandOutput(
            stdout=getattr(res, "stdout", "") or "",
            stderr=getattr(res, "stderr", "") or "",
            exit_code=int(getattr(res, "exit_code", 0)),
        )

    def lockdown_network(self, handle: SandboxHandle, allow_hosts: list[str] | None = None) -> str:
        policy = SandboxEgressPolicy(
            default="deny",
            allow=list(allow_hosts) if allow_hosts else None,
        )
        try:
            handle._raw.update_network(SandboxNetwork(egress=policy))
            mode = (
                "offline-deny-all"
                if not allow_hosts
                else f"custom-allowlist({len(allow_hosts)})"
            )
            handle.firewall_mode = mode
            return mode
        except ArchilApiError as exc:
            if exc.status == 403:
                handle.firewall_mode = "managed-free-allowlist"
                return handle.firewall_mode
            raise

    def stop_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        sb = handle._raw.stop(wait=True)
        handle._raw = sb
        handle.status = str(getattr(sb, "status", "stopped"))
        return handle

    def start_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        sb = handle._raw.start(wait=True)
        handle._raw = sb
        handle.status = str(getattr(sb, "status", "running"))
        return handle

    def pause_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        sb = handle._raw.pause(wait=True)
        handle._raw = sb
        handle.status = str(getattr(sb, "status", "paused"))
        return handle

    def resume_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        sb = handle._raw.resume(wait=True)
        handle._raw = sb
        handle.status = str(getattr(sb, "status", "running"))
        return handle

    def fork_sandbox(
        self,
        parent: SandboxHandle,
        name: str,
        *,
        role: str = "worker",
        labels: dict[str, str] | None = None,
    ) -> SandboxHandle:
        # Archil requires sandboxes with additional mounted disks to be stopped before forking.
        # Forks inherit the external disk mount and cold-boot from the saved root disk checkpoint.
        if parent.status == "running":
            self.stop_sandbox(parent)
        merged_labels = {"app": "starsift", "role": role}
        if labels:
            merged_labels.update(labels)
        child = parent._raw.fork(name=name, labels=merged_labels, wait=True)
        # Ensure child is running (forks from stopped sources may cold-boot or start ready)
        status = str(getattr(child, "status", "running"))
        if status == "stopped":
            child = child.start(wait=True)
            status = str(getattr(child, "status", "running"))
        return SandboxHandle(
            sandbox_id=child.id,
            name=name,
            role=role,
            status=status,
            parent_id=parent.sandbox_id,
            firewall_mode=parent.firewall_mode,
            _raw=child,
        )

    def expose_port(self, handle: SandboxHandle, port: int) -> str | None:
        url = handle._raw.expose_port(port)
        handle.exposed_url = url
        return url

    def run_background(self, handle: SandboxHandle, command: str, *, cwd: str | None = None) -> None:
        handle._raw.run(command, cwd=cwd, collect_output=False)

    def delete_sandbox(self, handle: SandboxHandle) -> None:
        if handle.status in ("running", "starting", "resuming"):
            try:
                self.stop_sandbox(handle)
            except ArchilError:
                pass
        handle._raw.delete()
        handle.status = "deleted"

    def close(self) -> None:
        self._client.close()


class LocalObservatoryBackend:
    """Local filesystem + subprocess backend for offline tests and dry runs without Archil creds."""

    backend_name = "local"

    def __init__(
        self,
        root_dir: str | Path = ".starsift_local_disk",
        disk_name: str = "starsift-local-observatory",
    ) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.disk_name = disk_name
        self.disk_id = f"dsk-local-{uuid.uuid5(uuid.NAMESPACE_DNS, disk_name).hex[:12]}"
        self.region = "local"
        self.mount_path = str(self.root)
        self._sandboxes: dict[str, SandboxHandle] = {}

    def ensure_disk(self, name: str | None = None) -> str:
        if name:
            self.disk_name = name
        self.root.mkdir(parents=True, exist_ok=True)
        return self.disk_id

    def _resolve(self, key: str) -> Path:
        clean = key.lstrip("/")
        target = (self.root / clean).resolve()
        if not str(target).startswith(str(self.root)):
            raise ValueError(f"Path escapes observatory root: {key}")
        return target

    def put_bytes(self, key: str, data: bytes, content_type: str | None = None) -> None:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._resolve(key).exists()

    def list_keys(self, prefix: str = "") -> list[str]:
        base = self._resolve(prefix) if prefix else self.root
        if not base.exists():
            return []
        keys: list[str] = []
        for p in sorted(base.rglob("*")):
            if p.is_file():
                keys.append(str(p.relative_to(self.root)))
        return keys

    def share_url(self, key: str, expires_in: int = 3600) -> str | None:
        path = self._resolve(key)
        return f"file://{path}" if path.exists() else None

    def grep_disk(self, directory: str, pattern: str) -> list[dict[str, Any]]:
        base = self._resolve(directory) if directory and directory != "." else self.root
        if not base.exists():
            return []
        rx = re.compile(pattern, re.IGNORECASE)
        matches: list[dict[str, Any]] = []
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.suffix.lower() in {".png", ".fits", ".npz", ".db"}:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for idx, line in enumerate(text.splitlines(), start=1):
                if rx.search(line):
                    matches.append(
                        {
                            "path": str(p.relative_to(self.root)),
                            "line_number": idx,
                            "line": line.strip()[:240],
                        }
                    )
                    if len(matches) >= 200:
                        return matches
        return matches

    def serverless_exec(self, command: str) -> CommandOutput:
        cmd = command.replace(MOUNT_PATH, str(self.root))
        proc = subprocess.run(
            ["bash", "-lc", cmd],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            timeout=120,
        )
        return CommandOutput(stdout=proc.stdout, stderr=proc.stderr, exit_code=proc.returncode)

    def create_base_sandbox(
        self,
        name: str,
        *,
        base_image: str = "python:3.12-slim",
        vcpu_count: int = 2,
        mem_size_mib: int = 2048,
        allow_network_hosts: list[str] | None = None,
    ) -> SandboxHandle:
        sid = f"sbx-local-{uuid.uuid4().hex[:10]}"
        fw = (
            f"simulated-allowlist({len(allow_network_hosts)})"
            if allow_network_hosts is not None
            else "simulated-unrestricted"
        )
        handle = SandboxHandle(sandbox_id=sid, name=name, role="base", status="running", firewall_mode=fw)
        self._sandboxes[sid] = handle
        return handle

    def exec_in_sandbox(
        self, handle: SandboxHandle, command: str, *, cwd: str | None = None, timeout: int = 300
    ) -> CommandOutput:
        cmd = command.replace(MOUNT_PATH, str(self.root))
        run_cwd = (cwd or str(self.root)).replace(MOUNT_PATH, str(self.root))
        proc = subprocess.run(
            ["bash", "-lc", cmd],
            cwd=run_cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return CommandOutput(stdout=proc.stdout, stderr=proc.stderr, exit_code=proc.returncode)

    def lockdown_network(self, handle: SandboxHandle, allow_hosts: list[str] | None = None) -> str:
        mode = (
            "simulated-offline-deny-all"
            if not allow_hosts
            else f"simulated-allowlist({len(allow_hosts)})"
        )
        handle.firewall_mode = mode
        return mode

    def stop_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        handle.status = "stopped"
        return handle

    def start_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        handle.status = "running"
        return handle

    def pause_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        handle.status = "paused"
        return handle

    def resume_sandbox(self, handle: SandboxHandle) -> SandboxHandle:
        handle.status = "running"
        return handle

    def fork_sandbox(
        self,
        parent: SandboxHandle,
        name: str,
        *,
        role: str = "worker",
        labels: dict[str, str] | None = None,
    ) -> SandboxHandle:
        if parent.status == "running":
            self.stop_sandbox(parent)
        sid = f"sbx-local-fork-{uuid.uuid4().hex[:8]}"
        child = SandboxHandle(
            sandbox_id=sid,
            name=name,
            role=role,
            status="running",
            parent_id=parent.sandbox_id,
            firewall_mode=parent.firewall_mode,
        )
        self._sandboxes[sid] = child
        return child

    def expose_port(self, handle: SandboxHandle, port: int) -> str | None:
        url = f"http://127.0.0.1:{port}"
        handle.exposed_url = url
        return url

    def run_background(self, handle: SandboxHandle, command: str, *, cwd: str | None = None) -> None:
        cmd = command.replace(MOUNT_PATH, str(self.root))
        subprocess.Popen(["bash", "-lc", cmd], cwd=cwd or str(self.root))

    def delete_sandbox(self, handle: SandboxHandle) -> None:
        handle.status = "deleted"
        self._sandboxes.pop(handle.sandbox_id, None)

    def close(self) -> None:
        pass


def reset_local_disk(root_dir: str | Path) -> None:
    path = Path(root_dir)
    if path.exists():
        shutil.rmtree(path)
