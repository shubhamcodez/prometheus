"""Download a prebuilt llama.cpp server for this OS/arch and run local GGUF models."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import httpx

from config import data_root

LLAMA_PORT = 8099
_MARKER_MAX = 64_000
_GH_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=25"
_PROC: subprocess.Popen | None = None
# Asset name fragments the accelerator layer asked for (None = this machine's default).
_VARIANT: list[str] | None = None


def use_assets(prefs: list[str] | None) -> None:
    """Pin the llama.cpp build (cuda, hip, sycl, vulkan, opencl, cpu ...) for the next start."""
    global _VARIANT
    _VARIANT = [p for p in (prefs or []) if p] or None


def runtime_dir() -> Path:
    p = data_root() / "models" / "llama-cpp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _is_arm64() -> bool:
    return platform.machine().lower() in ("arm64", "aarch64")


def _hw_devices() -> list[dict[str, Any]]:
    try:
        from agents.hardware import hardware_snapshot

        return list(hardware_snapshot().get("devices") or [])
    except Exception:
        return []


def _asset_preferences() -> list[str]:
    """Ordered llama.cpp asset name fragments for this machine."""
    if _VARIANT:
        return list(_VARIANT)
    try:
        from agents.hardware import hardware_snapshot

        hint = str(hardware_snapshot().get("recommended_runtime") or "")
    except Exception:
        hint = ""
    devices = _hw_devices()
    names = " ".join(str(d.get("name") or "") for d in devices).lower()
    vendors = {str(d.get("vendor") or "") for d in devices}
    nvidia = any(d.get("vendor") == "nvidia" and not d.get("memory_shared") for d in devices)
    amd = "amd" in vendors
    adreno = "adreno" in names or "qualcomm" in vendors
    arm = _is_arm64()

    prefs: list[str] = []
    if hint:
        prefs.append(hint)
    if sys.platform == "win32":
        if arm:
            # CPU first: Adreno OpenCL OOMs on multi-GB GGUFs (err=-5 ~2 GiB).
            prefs += ["win-cpu-arm64"]
            if adreno:
                prefs += ["win-opencl-adreno-arm64"]
        else:
            if nvidia:
                prefs += ["win-cuda-12.4-x64", "win-cuda-13.3-x64", "win-vulkan-x64", "win-cpu-x64"]
            elif amd:
                prefs += ["win-vulkan-x64", "win-rocm", "win-cpu-x64"]
            else:
                prefs += ["win-vulkan-x64", "win-cpu-x64"]
    elif sys.platform == "darwin":
        prefs += ["macos-arm64", "macos-x64"] if arm else ["macos-x64"]
    else:
        if arm:
            prefs += ["ubuntu-cpu-arm64", "bin-ubuntu"]
        elif nvidia:
            prefs += ["ubuntu-cuda", "ubuntu-vulkan-x64", "ubuntu-cpu-x64", "ubuntu-x64"]
        else:
            prefs += ["ubuntu-cpu-x64", "ubuntu-vulkan-x64", "ubuntu-x64"]
    # de-dupe preserve order
    seen: set[str] = set()
    out: list[str] = []
    for p in prefs:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _read_marker() -> dict[str, Any]:
    marker = runtime_dir() / "current.json"
    if not marker.is_file():
        return {}
    try:
        if marker.stat().st_size > _MARKER_MAX:
            return {}
        # utf-8-sig strips a BOM some Windows editors leave behind.
        with marker.open("r", encoding="utf-8-sig") as handle:
            text = handle.read(_MARKER_MAX)
            if handle.read(1):
                return {}
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, TypeError):
        return {}


def _asset_is_opencl(asset: str) -> bool:
    low = (asset or "").lower()
    return "opencl" in low or "adreno" in low


def _marker_prefers_refresh(marker: dict[str, Any]) -> bool:
    """True when a cached OpenCL Adreno build should be replaced by win-cpu-arm64."""
    prefs = _asset_preferences()
    if not prefs:
        return False
    asset = str(marker.get("asset") or "")
    if _VARIANT:
        return not any(p.lower() in asset.lower() for p in _VARIANT)
    if not asset or not _asset_is_opencl(asset):
        return False
    # Only stop retrying when a prior download already proved no CPU asset exists.
    if marker.get("cpu_refresh_attempted") and "cpu" not in asset.lower():
        # Still OpenCL after a CPU attempt — leave it unless prefs strongly want CPU
        # and the marker is stale from an older Prometheus build (no flag meaning).
        return False
    top = prefs[0].lower()
    return "cpu" in top and "cpu" not in asset.lower()


def _friendly_load_error(stderr: str) -> str:
    text = (stderr or "").strip()
    low = text.lower()
    if "opencl" in low and ("allocate" in low or "buffer" in low):
        return (
            "This GPU build could not reserve OpenCL memory for the model. "
            "Prometheus will prefer the CPU runtime on this PC; free RAM or pick a smaller model."
        )
    if "failed to allocate" in low or "unable to allocate" in low:
        return (
            "Not enough free memory to load this model. "
            "Close other apps, or download a smaller model in Settings."
        )
    if "failed to load model" in low or "model loading error" in low:
        return "llama-server could not load the model file."
    return "llama-server exited before it became healthy."


def _is_archive(name: str) -> bool:
    n = name.lower()
    return n.endswith(".zip") or n.endswith(".tar.gz") or n.endswith(".tgz")


_ASSET_NAME = re.compile(r"[A-Za-z0-9._-]{1,180}\Z")
_TAG_NAME = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")
_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)


def github_asset_url(url: str) -> str:
    """An https asset on GitHub's own hosts. Any other address is refused."""
    text = (url or "").strip()
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in _DOWNLOAD_HOSTS:
        return ""
    if parsed.username or parsed.password:
        return ""
    return text


def archive_path(name: str) -> Path | None:
    """A single archive file name inside the runtime directory."""
    text = (name or "").strip()
    if _ASSET_NAME.fullmatch(text) is None or not _is_archive(text):
        return None
    root = runtime_dir().resolve()
    path = (root / text).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def release_dir(tag: str) -> Path | None:
    """The extract folder for one release tag, inside the runtime directory."""
    text = (tag or "").strip()
    if _TAG_NAME.fullmatch(text) is None:
        return None
    root = runtime_dir().resolve()
    path = (root / text).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def _pick_asset(release: dict[str, Any]) -> dict[str, Any] | None:
    assets = [a for a in (release.get("assets") or []) if _is_archive(str(a.get("name") or ""))]
    if not assets:
        return None
    for pref in _asset_preferences():
        for a in assets:
            name = str(a.get("name") or "").lower()
            if pref.lower() in name and "bin-" in name:
                return a
    return None


def _find_server_exe(root: Path) -> Path | None:
    names = ("llama-server.exe", "llama-server")
    for n in names:
        direct = root / n
        if direct.is_file():
            return direct
    from tools.workspace_io import walk_tree

    for dirpath, _dirnames, filenames in walk_tree(root):
        if "llama-server.exe" in filenames:
            return Path(dirpath) / "llama-server.exe"
        if "llama-server" in filenames:
            return Path(dirpath) / "llama-server"
    return None


def binary_path() -> Optional[Path]:
    data = _read_marker()
    if data:
        exe = Path(str(data.get("exe") or ""))
        try:
            resolved = exe.resolve()
            resolved.relative_to(runtime_dir().resolve())
        except (OSError, ValueError):
            resolved = None
        else:
            if resolved.is_file():
                return resolved
    return _find_server_exe(runtime_dir())


def available() -> bool:
    return binary_path() is not None


def _safe_extract_member(dest: Path, name: str) -> Path:
    target = (dest / name).resolve()
    target.relative_to(dest.resolve())
    return target


_EXTRACT_MEMBER_MAX = 400_000_000
_EXTRACT_TOTAL_MAX = 800_000_000


def _zip_is_too_large(archive: zipfile.ZipFile) -> bool:
    total = 0
    for info in archive.infolist():
        size = int(info.file_size or 0)
        if size > _EXTRACT_MEMBER_MAX:
            return True
        total += size
        if total > _EXTRACT_TOTAL_MAX:
            return True
    return False


def _extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    dest = dest.resolve()
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive, "r") as zf:
            if _zip_is_too_large(zf):
                raise RuntimeError("The archive is too large to extract.")
            for info in zf.infolist():
                _safe_extract_member(dest, info.filename)
            zf.extractall(dest)
        return
    with tarfile.open(archive, "r:*") as tf:
        total = 0
        for member in tf.getmembers():
            if not member.isfile():
                continue
            size = int(member.size or 0)
            if size > _EXTRACT_MEMBER_MAX or total + size > _EXTRACT_TOTAL_MAX:
                raise RuntimeError("The archive is too large to extract.")
            total += size
        try:
            tf.extractall(dest, filter="data")
        except TypeError:
            for member in tf.getmembers():
                _safe_extract_member(dest, member.name)
            tf.extractall(dest)


def _emit_progress(progress_cb, message: str, **extra) -> None:
    if not progress_cb:
        return
    try:
        progress_cb(message, **extra)
    except TypeError:
        progress_cb(message)


def _download_asset(client, url: str, dest: Path, progress_cb, name: str) -> None:
    """Save one GitHub asset. A redirect to any other host is refused."""
    current = github_asset_url(url)
    if not current:
        raise RuntimeError("Refusing that llama.cpp download.")
    try:
        for _ in range(5):
            with client.stream("GET", current) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    loc = resp.headers.get("location") or ""
                    current = github_asset_url(urljoin(str(resp.url), loc))
                    if not current:
                        raise RuntimeError("Refusing that llama.cpp download.")
                    continue
                resp.raise_for_status()
                total_bytes = int(resp.headers.get("content-length") or 0)
                if total_bytes > _EXTRACT_TOTAL_MAX:
                    raise RuntimeError("The archive is too large to download.")
                got = 0
                last_pct = -1
                with dest.open("wb") as handle:
                    for chunk in resp.iter_bytes(1024 * 256):
                        got += len(chunk)
                        if got > _EXTRACT_TOTAL_MAX:
                            raise RuntimeError("The archive is too large to download.")
                        handle.write(chunk)
                        pct = int(100 * got / total_bytes) if total_bytes else 0
                        if pct == last_pct:
                            continue
                        last_pct = pct
                        _emit_progress(
                            progress_cb,
                            f"Downloading {name}",
                            progress=pct,
                            received=got,
                            total=total_bytes,
                        )
                return
        raise RuntimeError("Refusing that llama.cpp download.")
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def _infer_asset_label(exe: Optional[Path], marker: dict[str, Any]) -> str:
    asset = str(marker.get("asset") or "")
    if asset:
        return asset
    root = runtime_dir()
    try:
        for z in root.glob("*.zip"):
            name = z.name
            if _asset_is_opencl(name) or "cpu" in name.lower():
                return name
    except OSError:
        pass
    if exe and _asset_is_opencl(str(exe)):
        return "opencl-adreno"
    return ""


def _variants_path() -> Path:
    return runtime_dir() / "variants.json"


def _read_variants() -> dict[str, Any]:
    try:
        path = _variants_path()
        if path.is_file() and path.stat().st_size < _MARKER_MAX:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _remember_variant(payload: dict[str, Any]) -> None:
    data = _read_variants()
    data[str(payload.get("asset") or "")] = payload
    try:
        _variants_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _cached_variant() -> Path | None:
    """A build already extracted for the pinned variant; it becomes current again."""
    if not _VARIANT:
        return None
    root = runtime_dir().resolve()
    for pref in _VARIANT:
        for asset, payload in _read_variants().items():
            if pref.lower() not in asset.lower() or not isinstance(payload, dict):
                continue
            exe = Path(str(payload.get("exe") or ""))
            try:
                exe.resolve().relative_to(root)
            except (OSError, ValueError):
                continue
            if exe.is_file():
                (runtime_dir() / "current.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
                return exe
    return None


def ensure_binary(progress_cb=None) -> Path:
    cached = _cached_variant()
    if cached is not None:
        return cached
    existing = binary_path()
    marker = dict(_read_marker())
    if not marker.get("asset"):
        inferred = _infer_asset_label(existing, marker)
        if inferred:
            marker["asset"] = inferred
    if existing and not _marker_prefers_refresh(marker):
        return existing
    if existing and _marker_prefers_refresh(marker):
        _emit_progress(
            progress_cb,
            "Replacing Adreno OpenCL runtime with CPU build",
            progress=0,
        )
        try:
            (runtime_dir() / "current.json").unlink(missing_ok=True)
        except OSError:
            pass
        existing = None
    if progress_cb:
        progress_cb("Fetching llama.cpp release metadata")
    with httpx.Client(timeout=90.0, follow_redirects=False) as client:
        r = client.get(
            _GH_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "prometheus-desktop"},
        )
        r.raise_for_status()
        releases = r.json()
        if not isinstance(releases, list) or not releases:
            raise RuntimeError("Could not list llama.cpp releases.")
        asset = None
        tag = ""
        for rel in releases:
            if not any(_is_archive(str(a.get("name") or "")) for a in (rel.get("assets") or [])):
                continue
            asset = _pick_asset(rel)
            if asset:
                tag = str(rel.get("tag_name") or "latest")
                break
        if not asset:
            raise RuntimeError(
                "No llama.cpp build matches this OS/arch. "
                f"Looked for: {', '.join(_asset_preferences()) or 'unknown'}."
            )
        url = github_asset_url(str(asset.get("browser_download_url") or ""))
        name = str(asset.get("name") or "")
        dest_file = archive_path(name)
        if not url or dest_file is None:
            raise RuntimeError("Refusing that llama.cpp download.")
        _emit_progress(progress_cb, f"Downloading {name}", progress=0, received=0, total=0)
        _download_asset(client, url, dest_file, progress_cb, name)
    variant = re.sub(r"[^A-Za-z0-9._-]+", "-", name.split("-bin-", 1)[-1].rsplit(".zip", 1)[0].rsplit(".tar", 1)[0])[:60]
    extract = release_dir(f"{tag}-{variant}" if _VARIANT and variant else tag)
    if extract is None:
        raise RuntimeError("Refusing that llama.cpp download.")
    if progress_cb:
        progress_cb("Extracting llama.cpp")
    _extract(dest_file, extract)
    exe = _find_server_exe(extract)
    if not exe:
        raise RuntimeError("llama-server was not in the downloaded archive.")
    try:
        found = exe.resolve()
        found.relative_to(extract.resolve())
    except (OSError, ValueError):
        raise RuntimeError("llama-server was not in the downloaded archive.")
    exe = found
    if sys.platform != "win32":
        try:
            exe.chmod(exe.stat().st_mode | 0o111)
        except OSError:
            pass
    payload: dict[str, Any] = {"tag": tag, "exe": str(exe), "asset": name}
    prefs = _asset_preferences()
    wanted_cpu = bool(prefs and "cpu" in prefs[0].lower())
    if _asset_is_opencl(name) and wanted_cpu:
        # CPU was preferred but this release only shipped OpenCL for ARM — stop looping.
        payload["cpu_refresh_attempted"] = True
    (runtime_dir() / "current.json").write_text(
        json.dumps(payload, indent=2),
        encoding="utf-8",
    )
    _remember_variant(payload)
    return exe


def stop_server(*, force: bool = False) -> None:
    global _PROC
    if _PROC is None:
        _kill_port_listeners()
        return
    try:
        _PROC.terminate()
        _PROC.wait(timeout=1.2 if force else 8)
    except Exception:
        try:
            _PROC.kill()
        except Exception:
            pass
    try:
        if _PROC is not None and _PROC.poll() is None:
            _PROC.kill()
    except Exception:
        pass
    _PROC = None
    _kill_port_listeners()


def _kill_port_listeners() -> None:
    """Clear a leftover llama-server that this process no longer owns (sidecar restart)."""
    if sys.platform != "win32":
        return
    try:
        out = subprocess.check_output(
            ["netstat", "-ano"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return
    needle = f":{LLAMA_PORT} "
    pids: set[int] = set()
    for line in out.splitlines():
        if needle not in line or "LISTENING" not in line.upper():
            continue
        parts = line.split()
        if not parts:
            continue
        try:
            pids.add(int(parts[-1]))
        except ValueError:
            continue
    for pid in pids:
        if pid <= 0:
            continue
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F", "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass


def _cpu_thread_count() -> int:
    n = os.cpu_count() or 4
    # Leave a couple of cores for the UI/sidecar; never go below 2.
    return max(2, min(n, max(2, n - 2)))


def _health_ready(base: str) -> tuple[bool, str]:
    """True when llama-server has finished loading (not merely listening)."""
    try:
        with httpx.Client(timeout=httpx.Timeout(0.8, connect=0.35)) as client:
            h = client.get(f"{base}/health")
            body = ""
            try:
                body = h.text or ""
            except Exception:
                body = ""
            low = body.lower()
            if h.status_code == 503 or "loading model" in low:
                return False, "loading"
            if h.status_code != 200:
                return False, f"http {h.status_code}"
            try:
                data = h.json()
            except Exception:
                data = None
            if isinstance(data, dict):
                status = str(data.get("status") or "").lower()
                if status and status not in ("ok", "healthy", "ready"):
                    return False, status or "not-ready"
            return True, "ok"
    except Exception as e:
        return False, str(e)


def probe_health() -> dict[str, Any]:
    """UI-facing server state: idle | loading | ready."""
    from agents.lifecycles.model_job import RuntimeHealth, classify_runtime_health

    base = f"http://127.0.0.1:{LLAMA_PORT}"
    alive = server_process_alive()
    ok, detail = _health_ready(base)
    loading = (not ok) and (
        detail == "loading" or (alive and detail not in ("ok",)) or alive
    )
    status = classify_runtime_health(ready=ok, process_alive=alive, loading=loading)
    if status == RuntimeHealth.READY:
        return {
            "status": status.value,
            "ready": True,
            "detail": "ok",
            "process_alive": alive,
            "runtime": active_runtime_label(),
        }
    if status == RuntimeHealth.LOADING:
        return {
            "status": status.value,
            "ready": False,
            "detail": detail or ("starting" if alive else "loading"),
            "process_alive": alive,
            "runtime": active_runtime_label(),
        }
    return {
        "status": status.value,
        "ready": False,
        "detail": detail or "idle",
        "process_alive": False,
        "runtime": active_runtime_label(),
    }


def server_process_alive() -> bool:
    return _PROC is not None and _PROC.poll() is None


def wait_until_ready(*, timeout_sec: float = 120.0) -> bool:
    """Poll /health until the model is loaded or the process dies."""
    base = f"http://127.0.0.1:{LLAMA_PORT}"
    deadline = time.time() + max(5.0, float(timeout_sec))
    while time.time() < deadline:
        if _PROC is not None and _PROC.poll() is not None:
            # Process died — but an orphan on the same port may still be loading.
            ok, detail = _health_ready(base)
            if ok:
                return True
            if detail != "loading":
                return False
        else:
            ok, _ = _health_ready(base)
            if ok:
                return True
        time.sleep(0.5)
    return False


def last_server_error_tail(limit: int = 1200) -> str:
    err_path = runtime_dir() / "llama-server.last.err"
    try:
        return err_path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def start_server(model_path: str, n_ctx: int = 4096, *, ngl: int | None = None) -> str:
    """Start llama-server and return the OpenAI-compatible base URL."""
    global _PROC
    base = f"http://127.0.0.1:{LLAMA_PORT}"
    if _VARIANT and _marker_prefers_refresh(_read_marker()):
        stop_server()
    # Keep a healthy server that this process already owns.
    if server_process_alive():
        ok, detail = _health_ready(base)
        if ok:
            return f"{base}/v1"
        if detail == "loading" and wait_until_ready(timeout_sec=180.0):
            return f"{base}/v1"
    # Orphan from a previous sidecar: wait if it is mid-load, else replace it.
    ok, detail = _health_ready(base)
    if ok:
        return f"{base}/v1"
    if detail == "loading" and wait_until_ready(timeout_sec=180.0):
        return f"{base}/v1"
    stop_server()
    exe = ensure_binary()
    marker = _read_marker()
    asset = str(marker.get("asset") or "")
    threads = _cpu_thread_count()
    args = [
        str(exe),
        "-m",
        model_path,
        "--host",
        "127.0.0.1",
        "--port",
        str(LLAMA_PORT),
        "-c",
        str(n_ctx),
        # One slot: multi-slot defaults multiply KV RAM and slow first load.
        "-np",
        "1",
        "-t",
        str(threads),
        "--jinja",
    ]
    # Dedicated NVIDIA can offload layers; Adreno OpenCL OOMs on multi-GB GGUFs.
    if ngl is not None:
        args.extend(["-ngl", str(int(ngl))])
    elif _asset_is_opencl(asset) or _asset_is_opencl(str(exe)):
        args.extend(["-ngl", "0"])
    elif "cuda" in asset.lower() or "cuda" in str(exe).lower():
        args.extend(["-ngl", "99"])
    else:
        # CPU / Vulkan ARM builds: keep weights on CPU unless CUDA was selected.
        args.extend(["-ngl", "0"])
    from tools.win_subprocess import popen_hidden

    err_path = runtime_dir() / "llama-server.last.err"
    try:
        err_path.unlink(missing_ok=True)
    except OSError:
        pass
    err_handle = open(err_path, "wb")
    try:
        _PROC = popen_hidden(
            args,
            cwd=str(exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=err_handle,
        )
    except Exception:
        err_handle.close()
        raise
    # 7B Q4 on Snapdragon CPU often needs >90s to map weights into RAM.
    deadline = time.time() + 240
    last_err = ""
    try:
        while time.time() < deadline:
            if _PROC.poll() is not None:
                try:
                    err_handle.flush()
                except Exception:
                    pass
                detail = ""
                try:
                    detail = err_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                except OSError:
                    detail = ""
                raise RuntimeError(_friendly_load_error(detail))
            ok, detail = _health_ready(base)
            if ok:
                return f"{base}/v1"
            last_err = detail
            time.sleep(0.4)
        raise RuntimeError(
            f"llama-server did not finish loading the model: {last_err or 'timeout'}. "
            "On Snapdragon PCs Prometheus uses the CPU runtime (Adreno OpenCL cannot hold "
            "typical chat GGUFs; Hexagon NPU is not available to llama.cpp)."
        )
    finally:
        try:
            err_handle.close()
        except Exception:
            pass


def openai_base_url() -> str:
    return f"http://127.0.0.1:{LLAMA_PORT}/v1"


def active_runtime_label() -> str:
    """Short label for Settings / errors (cpu / opencl / cuda / …)."""
    marker = _read_marker()
    asset = str(marker.get("asset") or "").lower()
    if "opencl" in asset or "adreno" in asset:
        return "opencl-adreno"
    if "cuda" in asset:
        return "cuda"
    if "vulkan" in asset:
        return "vulkan"
    if "cpu" in asset:
        return "cpu"
    if asset:
        return asset.split("bin-", 1)[-1].replace(".zip", "")[:40] or "llama.cpp"
    return "llama.cpp"
