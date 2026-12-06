"""Tripo direct API client: the project's default 3D route (generation -> Smart Retopology -> Smart UV).

Standard library only (Python 3.10+). Talks to Tripo's v3 REST API, https://openapi.tripo3d.ai/v3
(docs: https://developers.tripo3d.ai/llms.txt; parameter names verified 2026-12-02, see sensei/pipeline/tools.md).

The API key comes ONLY from the environment variable TRIPO_API_KEY. On Windows, when the running process was
started before the variable was set, it is read from the user's persistent environment (HKCU\\Environment), so a
new `setx` works without restarting the app. The key is never printed, logged or written anywhere.

Command line (from the project root):
    python sensei/scripts/tripo/tripo_client.py check                 # connection + balance (session-start check)
    python sensei/scripts/tripo/tripo_client.py balance
    python sensei/scripts/tripo/tripo_client.py task <task_id>        # status of one task (JSON)
    python sensei/scripts/tripo/tripo_client.py route <image> <asset_id> <out_dir> [--size small|medium|large]
                                         [--face-limit N] [--quad] [--no-retopo] [--model v3.1-20260211]
                                         [--gen-face-limit N] [--texture-quality detailed]
    python sensei/scripts/tripo/tripo_client.py batch <jobs.json> <out_dir>   # several routes in parallel

Which steps run depends on poly_mode (pipeline/settings.md): tripo-retopo = the full route below;
as-delivered = `--no-retopo --gen-face-limit <generated_poly ceiling>` (generation only, mesh kept as delivered).

Python:
    from tripo_client import Tripo, run_route, run_batch
    t = Tripo(); t.balance()

Route (one asset):
    1. upload the product image                     POST /files            -> file_token
    2. image_to_model (H3.1, textured + PBR)        POST /generation/image-to-model
    3. Smart Retopology + Smart UV in one task      POST /mesh/decimate  model=v3.0, face_limit, smart_uv=true, bake=true
    4. download raw (step 2) and final (step 3) GLBs + preview renders into <out_dir>, with route.json
Blender never reduces the mesh: step 3 is the only allowed way to a lighter mesh (pipeline/settings.md poly_mode).
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# International platform (keys from developers.tripo3d.ai, billed in USD, 1 credit = $0.01). The China platform
# (developers.tripo3d.com, CNY) uses https://openapi.tripo3d.com/v3 and its own keys: set TRIPO_API_BASE for it.
BASE = os.environ.get("TRIPO_API_BASE", "https://openapi.tripo3d.ai/v3")
ENV_VAR = "TRIPO_API_KEY"

# Latest H-series model on 2026-12-02. Check Tripo's models page when a new one ships; never trust this blindly.
DEFAULT_MODEL = "v3.1-20260211"
# poly_mode tripo-retopo targets by size class (pipeline/settings.md). Tripo's retopology
# range is 500-20,000 tris (500-10,000 quads), so large props are retopologised adaptively (None).
# small-simple: very simple shapes only. Composite piles (a basket of apples) use "medium" whatever their size.
FACE_TARGETS = {"small": 10000, "small-simple": 5000, "medium": 20000, "large": None}

TERMINAL = {"success", "failed", "cancelled", "banned", "expired"}


class TripoError(RuntimeError):
    pass


def api_key() -> str:
    key = os.environ.get(ENV_VAR, "").strip()
    if not key and sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                key = str(winreg.QueryValueEx(k, ENV_VAR)[0]).strip()
        except OSError:
            key = ""
    if not key:
        raise TripoError(f"{ENV_VAR} is not set. Create a key at https://developers.tripo3d.ai/en/keys and run "
                         f"`setx {ENV_VAR} <key>` yourself (never paste it into chat or a file).")
    return key


class Tripo:
    def __init__(self, key: str | None = None, timeout: float = 60.0):
        self._key = key or api_key()
        self.timeout = timeout

    # --- transport -------------------------------------------------------------------------------------------
    def _request(self, method: str, path: str, body: dict | None = None, data: bytes | None = None,
                 ctype: str | None = None, retries: int = 6) -> dict:
        url = path if path.startswith("http") else BASE + path
        if body is not None:
            data = json.dumps(body).encode()
            ctype = "application/json"
        delay = 1.0
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self._key}")
            if ctype:
                req.add_header("Content-Type", ctype)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    out = json.loads(r.read().decode() or "{}")
            except urllib.error.HTTPError as e:
                txt = e.read().decode(errors="replace")
                if e.code in (429, 502, 503, 504) and attempt < retries:
                    wait = float(e.headers.get("Retry-After") or delay)
                    time.sleep(min(wait, 32))
                    delay = min(delay * 2, 32)
                    continue
                raise TripoError(f"HTTP {e.code} on {method} {path}: {txt[:500]}") from None
            except urllib.error.URLError as e:
                if attempt < retries:
                    time.sleep(delay)
                    delay = min(delay * 2, 32)
                    continue
                raise TripoError(f"network error on {method} {path}: {e.reason}") from None
            if out.get("code", 0) != 0:
                raise TripoError(f"Tripo error {out.get('code')} on {method} {path}: {out.get('message') or out}")
            return out.get("data", out)
        raise TripoError(f"gave up on {method} {path}")

    # --- account ---------------------------------------------------------------------------------------------
    def balance(self) -> dict:
        return self._request("GET", "/account/balance")

    # --- files -----------------------------------------------------------------------------------------------
    def upload(self, path: str | Path) -> str:
        """Upload an image or mesh (multipart, field `file`); returns its file_token."""
        p = Path(path)
        boundary = uuid.uuid4().hex
        mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{p.name}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode()
        data = head + p.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        out = self._request("POST", "/files", data=data, ctype=f"multipart/form-data; boundary={boundary}")
        return out["file_token"]

    # --- tasks -----------------------------------------------------------------------------------------------
    def image_to_model(self, image_input: str, model: str = DEFAULT_MODEL, **opts) -> str:
        """image_input: a file_token, an https URL or an image task_id. opts: texture, pbr, texture_quality,
        geometry_quality, face_limit, smart_low_poly, quad, auto_size, texture_alignment, orientation, ..."""
        body = {"input": image_input, "model": model, "texture": True, "pbr": True}
        body.update({k: v for k, v in opts.items() if v is not None})
        return self._request("POST", "/generation/image-to-model", body)["task_id"]

    def retopology(self, model_input: str, face_limit: int | None = 5000, quad: bool = False,
                   smart_uv: bool = True, bake: bool = True, model: str = "v3.0") -> str:
        """Smart Retopology (`highpoly_to_lowpoly`). smart_uv needs model v3.0. face_limit None = adaptive."""
        if face_limit is not None:      # Tripo's documented range for v2.0/v3.0; outside it the task is refused
            hi = 10000 if quad else 20000
            if not 500 <= int(face_limit) <= hi:
                raise TripoError(f"retopology face_limit {face_limit} outside 500-{hi} ({'quad' if quad else 'tri'}); "
                                 "use None (adaptive) for large props")
        if smart_uv and model != "v3.0":
            raise TripoError("smart_uv needs retopology model v3.0")
        body = {"input": model_input, "model": model, "quad": quad, "bake": bake}
        if smart_uv:
            body["smart_uv"] = True
        if face_limit is not None:
            body["face_limit"] = int(face_limit)
        return self._request("POST", "/mesh/decimate", body)["task_id"]

    def smart_uv(self, model_input: str, bake: bool = True) -> str:
        """Dedicated Smart UV task (`mesh_uv`, 20 credits, input <= 80K equivalent tris)."""
        return self._request("POST", "/mesh/uv", {"input": model_input, "bake": bake})["task_id"]

    def texture(self, model_input: str, **opts) -> str:
        """Tripo Texture (`texture_model`). opts: texture_prompt, pbr, texture_quality, texture_alignment, ..."""
        return self._request("POST", "/models/texture", {"input": model_input, **opts})["task_id"]

    def convert(self, model_input: str, fmt: str = "FBX", **opts) -> str:
        return self._request("POST", "/models/convert", {"input": model_input, "format": fmt, **opts})["task_id"]

    def task(self, task_id: str) -> dict:
        return self._request("GET", f"/tasks/{task_id}")

    def wait(self, task_id: str, timeout: float = 1800, interval: float = 3.0, log=None) -> dict:
        t0, last = time.time(), None
        while True:
            d = self.task(task_id)
            st = d.get("status")
            if log and (st, d.get("progress")) != last:
                log(f"  {d.get('type')} {task_id[:8]} {st} {d.get('progress')}%")
                last = (st, d.get("progress"))
            if st in TERMINAL:
                if st != "success":
                    raise TripoError(f"task {task_id} {st}: {d.get('error_code')} {d.get('error_message')}")
                return d
            if time.time() - t0 > timeout:
                raise TripoError(f"task {task_id} still {st} after {timeout:.0f} s")
            time.sleep(interval)

    def download_outputs(self, task_id: str, out_dir: Path, stem: str) -> dict:
        """Re-query the task (signed URLs expire after ~5 min) and save every *_url output as <stem>_<field>.<ext>."""
        d = self.task(task_id)
        saved = {}
        for field, url in (d.get("output") or {}).items():
            if not (isinstance(url, str) and url.startswith("http")):
                continue
            ext = Path(url.split("?")[0]).suffix or ".bin"
            dst = out_dir / f"{stem}_{field.removesuffix('_url')}{ext}"
            with urllib.request.urlopen(url, timeout=300) as r:   # signed CDN URL: no auth header
                dst.write_bytes(r.read())
            saved[field] = dst.name
        return saved


# --- source-image guard ----------------------------------------------------------------------------------------
def manifest_image(image: str | Path, asset_id: str) -> tuple[Path | None, str | None]:
    """The source image the environment's manifest.md names for asset_id: (manifest path, image path relative to the
    environment), or (None, None) when the image isn't inside an environment or the manifest has no row for it.
    Reads the table whose header has a "Ref image" column; with several images in the cell, the one marked "(chosen)"
    wins, else a single one."""
    img = Path(image).resolve()
    env = next((d for d in img.parents if (d / "manifest.md").exists()), None)
    if env is None:
        return None, None
    man = env / "manifest.md"
    col = None
    for line in man.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            col = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if "Ref image" in cells:
            col = cells.index("Ref image")
            continue
        if col is None or len(cells) <= col or cells[0].strip("`") != asset_id:
            continue
        cell = cells[col]
        paths = re.findall(r"`([^`]+\.(?:png|jpe?g|webp))`([^`]*)", cell)
        chosen = [p for p, after in paths if "(chosen)" in after]
        if chosen:
            return man, chosen[0]
        if len(paths) == 1:
            return man, paths[0][0]
        return man, None
    return None, None


def check_source_image(image: str | Path, asset_id: str, allow_other: bool = False) -> None:
    """Refuse to spend credits on an image the manifest doesn't name for this asset (a barrel was once generated from
    the first candidate instead of the chosen tall image). allow_other skips it for a
    deliberate test of another image."""
    man, rel = manifest_image(image, asset_id)
    if man is None or rel is None or allow_other:
        return
    want = (man.parent / rel).resolve()
    if Path(image).resolve() != want:
        raise TripoError(f"{asset_id}: manifest.md names {rel} as the source image, not {Path(image).name}. "
                         "Use that image, fix the manifest, or pass allow_other_image / --allow-other-image.")


# --- route ---------------------------------------------------------------------------------------------------
def run_route(image: str, asset_id: str, out_dir: str, size: str = "small", face_limit: int | None = -1,
              quad: bool = False, retopo: bool = True, model: str = DEFAULT_MODEL, gen_opts: dict | None = None,
              client: Tripo | None = None, log=print, allow_other_image: bool = False) -> dict:
    """The default route for one asset. Writes <out_dir>/<asset_id>_raw_model.glb (generation, untouched),
    <asset_id>_final_model.glb (retopo + smart UV), previews and route.json (task ids, credits, tris target, times)."""
    check_source_image(image, asset_id, allow_other_image)
    t = client or Tripo()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = FACE_TARGETS[size] if face_limit == -1 else face_limit
    rec = {"asset_id": asset_id, "image": str(image), "model": model, "size_class": size, "face_limit": target,
           "quad": quad, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": []}
    t0 = time.time()
    token = t.upload(image)
    tid = t.image_to_model(token, model=model, **(gen_opts or {}))
    log(f"[{asset_id}] image_to_model {tid}")
    d = t.wait(tid, log=log)
    rec["steps"].append({"step": "image_to_model", "task_id": tid, "credits": d.get("credits_consumed"),
                         "seconds": round(time.time() - t0, 1), "opts": gen_opts or {},
                         "files": t.download_outputs(tid, out, f"{asset_id}_raw")})
    if retopo:
        t1 = time.time()
        rid = t.retopology(tid, face_limit=target, quad=quad, smart_uv=True, bake=True)
        log(f"[{asset_id}] retopology {rid} (face_limit={target}, quad={quad}, smart_uv)")
        d = t.wait(rid, log=log)
        rec["steps"].append({"step": "retopology+smart_uv", "task_id": rid, "credits": d.get("credits_consumed"),
                             "seconds": round(time.time() - t1, 1),
                             "files": t.download_outputs(rid, out, f"{asset_id}_final")})
    rec["seconds_total"] = round(time.time() - t0, 1)
    rec["credits_total"] = sum(float(s["credits"] or 0) for s in rec["steps"])
    (out / "route.json").write_text(json.dumps(rec, indent=2))
    log(f"[{asset_id}] done in {rec['seconds_total']} s, {rec['credits_total']} credits -> {out}")
    return rec


def run_batch(jobs: list[dict], out_root: str, max_workers: int = 5) -> list[dict]:
    """Several routes at once. Each job: {"image", "asset_id", optional "size", "face_limit", "quad", "gen_opts"}.
    Tripo's default concurrency is 10 H-series generations and 10 mesh operations per account; extra jobs queue
    (429 code 2000 is retried with Retry-After)."""
    for j in jobs:      # every image checked before any job spends credits
        check_source_image(j["image"], j["asset_id"], j.get("allow_other_image", False))
    t = Tripo()

    def one(j):
        try:
            return run_route(j["image"], j["asset_id"], str(Path(out_root) / j["asset_id"]), j.get("size", "small"),
                             j.get("face_limit", -1), j.get("quad", False), j.get("retopo", True),
                             j.get("model", DEFAULT_MODEL), j.get("gen_opts"), client=t,
                             allow_other_image=j.get("allow_other_image", False))
        except Exception as e:  # keep the other jobs running
            return {"asset_id": j["asset_id"], "error": str(e)}

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        res = list(ex.map(one, jobs))
    print(f"batch of {len(jobs)} finished in {time.time() - t0:.0f} s")
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--quiet", action="store_true", help="one status line, exit 0 even when not connected")
    sub.add_parser("balance")
    s = sub.add_parser("task")
    s.add_argument("task_id")
    r = sub.add_parser("route")
    r.add_argument("image")
    r.add_argument("asset_id")
    r.add_argument("out_dir")
    r.add_argument("--size", default="small", choices=list(FACE_TARGETS))
    r.add_argument("--face-limit", type=int, default=-1, help="override the size target; 0 = adaptive")
    r.add_argument("--quad", action="store_true")
    r.add_argument("--no-retopo", action="store_true")
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--texture-quality", default=None, choices=["fast", "standard", "detailed", "extreme"])
    r.add_argument("--gen-face-limit", type=int, default=None,
                   help="face_limit at generation (poly_mode as-delivered: the generated_poly ceiling, e.g. 40000)")
    r.add_argument("--allow-other-image", action="store_true",
                   help="skip the check that the image is the one manifest.md names for the asset")
    b = sub.add_parser("batch")
    b.add_argument("jobs_json")
    b.add_argument("out_root")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        try:
            bal = Tripo(timeout=10).balance()
            print(f"Tripo API: connected, balance {bal.get('balance')} credits "
                  f"({bal.get('frozen')} frozen)")
            return 0
        except TripoError as e:
            print(f"Tripo API: NOT connected - {e}")
            return 0 if a.quiet else 1
    if a.cmd == "balance":
        print(json.dumps(Tripo().balance(), indent=2))
    elif a.cmd == "task":
        print(json.dumps(Tripo().task(a.task_id), indent=2))
    elif a.cmd == "route":
        fl = None if a.face_limit == 0 else a.face_limit
        gen = {k: v for k, v in (("texture_quality", a.texture_quality), ("face_limit", a.gen_face_limit)) if v}
        run_route(a.image, a.asset_id, a.out_dir, a.size, fl, a.quad, not a.no_retopo, a.model, gen,
                  allow_other_image=a.allow_other_image)
    elif a.cmd == "batch":
        jobs = json.loads(Path(a.jobs_json).read_text())
        print(json.dumps(run_batch(jobs, a.out_root), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
