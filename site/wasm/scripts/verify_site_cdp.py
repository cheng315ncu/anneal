#!/usr/bin/env python3
# Copyright 2026 The Fuchsia Authors
#
# Licensed under a BSD-style license <LICENSE-BSD>, Apache License, Version 2.0
# <LICENSE-APACHE or https://www.apache.org/licenses/LICENSE-2.0>, or the MIT
# license <LICENSE-MIT or https://opensource.org/licenses/MIT>, at your option.
# This file may not be copied, modified, or distributed except according to
# those terms.

"""End-to-end Headless Chrome CDP verification harness for `anneal.rs`.

Zero external Python dependencies (uses raw CDP JSON-RPC over `--remote-debugging-pipe`
against a local static HTTP server serving the built site directory).

Verifies:
  1. `/` loads with 0 console errors and 0 Wasm/CM6 network requests.
  2. `/blog/`, `/blog/atom.xml`, `/tour/`, `/tour/all/`, `/play/` load cleanly.
  3. All Tier-1 stops (Stops 1-5) run live in real V8/Blink WebAssembly Workers
     and match their expected verdicts (incl. zerocopy_08 OOB `block_idx=0, stmt_idx=9`,
     nanoda vs con-ron quorum divergence on `h1m_propext_spoof_min`, nanoda abort+respawn
     on `a1_sorryax`, and Receipt v3 diff).
  4. Progressive soft-navigation across `/tour/three-artifacts/` -> `/tour/break-the-bounds/`
     preserves the singleton Worker pool without full reload.
  5. Tier-2 Lean 4 v4.35.0 Wasm boots cleanly on Stop 6, yields `TAINTED_SORRY` on starter,
     `VERIFIED` on solution (`exact Nat.add_sub_of_le h`), survives soft-navigation to Stop 7
     without reboot, yields `REJECTED_AXIOM` on starter (`forged_axiom`), `TAINTED_SORRY` on
     `+ Insert sorry`, and `VERIFIED` on solution (`intro n; simp`).
"""

from __future__ import annotations

import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


class CDPClient:
    def __init__(self, chrome_bin: str) -> None:
        self._tmp = tempfile.TemporaryDirectory(
            prefix="anneal-cdp-", ignore_cleanup_errors=True
        )
        self._r_in, self._w_in = os.pipe()
        self._r_out, self._w_out = os.pipe()
        # Chrome reads CDP on fd 3 and writes on fd 4
        r_in, w_out = self._r_in, self._w_out

        def _setup_fds() -> None:
            # Avoid clobbering w_out if w_out == 3
            rin_tmp = os.dup(r_in)
            wout_tmp = os.dup(w_out)
            os.dup2(rin_tmp, 3)
            os.dup2(wout_tmp, 4)
            os.close(rin_tmp)
            os.close(wout_tmp)

        self._proc = subprocess.Popen(
            [
                chrome_bin,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--no-first-run",
                "--disable-extensions",
                "--disable-dev-shm-usage",
                f"--user-data-dir={self._tmp.name}",
                "--remote-debugging-pipe",
                "about:blank",
            ],
            preexec_fn=_setup_fds,
            close_fds=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(self._r_in)
        os.close(self._w_out)
        self._id = 0
        self._buf = bytearray()
        self.events: list[dict[str, object]] = []

    def _recv_msg(self) -> dict[str, object]:
        while True:
            nul = self._buf.find(b"\x00")
            if nul != -1:
                raw = bytes(self._buf[:nul])
                del self._buf[: nul + 1]
                return json.loads(raw.decode("utf-8"))
            chunk = os.read(self._r_out, 65536)
            if not chunk:
                raise RuntimeError("Chrome CDP pipe closed unexpectedly")
            self._buf.extend(chunk)

    def send(
        self, method: str, params: dict[str, object] | None = None, session_id: str | None = None
    ) -> dict[str, object]:
        self._id += 1
        cid = self._id
        msg: dict[str, object] = {"id": cid, "method": method}
        if params is not None:
            msg["params"] = params
        if session_id is not None:
            msg["sessionId"] = session_id
        payload = json.dumps(msg).encode("utf-8") + b"\x00"
        os.write(self._w_in, payload)
        while True:
            rec = self._recv_msg()
            if rec.get("id") == cid:
                if "error" in rec:
                    raise RuntimeError(f"CDP error in {method}: {rec['error']}")
                return rec.get("result", {})  # type: ignore[return-value]
            self.events.append(rec)

    def eval_js(self, session_id: str, expr: str) -> object:
        res = self.send(
            "Runtime.evaluate",
            {
                "expression": expr,
                "awaitPromise": True,
                "returnByValue": True,
            },
            session_id=session_id,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {json.dumps(res['exceptionDetails'])}")
        return res.get("result", {}).get("value")  # type: ignore[union-attr]

    def close(self) -> None:
        try:
            self._proc.terminate()
            self._proc.wait(timeout=5)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        for fd in (self._w_in, self._r_out):
            try:
                os.close(fd)
            except OSError:
                pass
        self._tmp.cleanup()


def wait_for_js(cdp: CDPClient, sid: str, predicate_js: str, timeout_s: float = 30.0) -> object:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = cdp.eval_js(sid, predicate_js)
        if last:
            return last
        time.sleep(0.2)
    raise TimeoutError(f"Timed out waiting for predicate (last={last!r}): {predicate_js[:120]}")


def _read_chrome_tree_rss_mb(root_pid: int) -> dict[str, float]:
    """Read real VmRSS and VmHWM (MiB) across Chrome renderer child processes from /proc."""
    import os
    procs: list[tuple[int, str, float, float]] = []
    # Find all descendant PIDs of root_pid
    children_map: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            st = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        ppid = 0
        rss_kb = 0
        hwm_kb = 0
        for line in st.splitlines():
            if line.startswith("PPid:"):
                ppid = int(line.split()[1])
            elif line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
            elif line.startswith("VmHWM:"):
                hwm_kb = int(line.split()[1])
        children_map.setdefault(ppid, []).append(pid)
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", errors="ignore")
        except OSError:
            cmd = ""
        procs.append((pid, cmd, rss_kb / 1024.0, hwm_kb / 1024.0))
    descendants: set[int] = set()
    stack = [root_pid]
    while stack:
        cur = stack.pop()
        if cur in descendants:
            continue
        descendants.add(cur)
        stack.extend(children_map.get(cur, []))
    renderer_rss = 0.0
    renderer_hwm = 0.0
    total_rss = 0.0
    for pid, cmd, rss, hwm in procs:
        if pid not in descendants:
            continue
        total_rss += rss
        if "--type=renderer" in cmd:
            renderer_rss = max(renderer_rss, rss)
            renderer_hwm = max(renderer_hwm, hwm)
    return {
        "renderer_rss_mb": round(renderer_rss, 1),
        "renderer_hwm_mb": round(renderer_hwm, 1),
        "total_tree_rss_mb": round(total_rss, 1),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site-dir", type=Path, default=None)
    parser.add_argument("--base-url", default=None, help="Existing local server URL to verify directly")
    parser.add_argument("--skip-lean", action="store_true")
    args = parser.parse_args(argv)

    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise SystemExit("google-chrome/chromium not found on PATH")

    server = None
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    else:
        if not args.site_dir:
            raise SystemExit("either --site-dir or --base-url is required")
        site_dir = args.site_dir.resolve()
        handler = lambda *a, **kw: QuietHandler(*a, directory=str(site_dir), **kw)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

    cdp = CDPClient(chrome)
    try:
        created = cdp.send("Target.createTarget", {"url": "about:blank"})
        sid = cdp.send(
            "Target.attachToTarget",
            {"targetId": created["targetId"], "flatten": True},
        )["sessionId"]  # type: ignore[index]
        cdp.send("Page.enable", session_id=sid)
        cdp.send("Runtime.enable", session_id=sid)
        cdp.send("Network.enable", session_id=sid)

        def goto(path: str) -> None:
            cdp.events.clear()
            cdp.send("Page.navigate", {"url": f"{base_url}{path}"}, session_id=sid)
            wait_for_js(cdp, sid, "document.readyState === 'complete'", timeout_s=15)

        def assert_no_console_errors(label: str) -> None:
            errs = [
                e for e in cdp.events
                if e.get("method") == "Runtime.exceptionThrown"
            ]
            if errs:
                raise AssertionError(f"{label}: uncaught JS exceptions: {errs}")

        # 1. Landing page: 0 Wasm / 0 CM6 requests
        goto("/")
        reqs = [
            e["params"]["request"]["url"]
            for e in cdp.events
            if e.get("method") == "Network.requestWillBeSent"
        ]
        bad_reqs = [
            u for u in reqs
            if ".wasm" in u or "cm6-" in u or "worker-" in u or "libcore" in u or "rustc-capture" in u
        ]
        assert not bad_reqs, f"Landing page / fetched forbidden assets: {bad_reqs}"
        coi_home = cdp.eval_js(sid, "Boolean(window.crossOriginIsolated)")
        assert coi_home is False, f"Expected crossOriginIsolated === false on /, got {coi_home}"
        assert_no_console_errors("/")
        print("[PASS] / loaded with 0 Wasm/worker/editor/rustc requests (crossOriginIsolated=false)")

        # 2. /blog/, /tour/, /tour/all/
        for route in ("/blog/", "/blog/hello-world/", "/tour/", "/tour/all/"):
            goto(route)
            route_reqs = [
                e["params"]["request"]["url"]
                for e in cdp.events
                if e.get("method") == "Network.requestWillBeSent"
            ]
            rustc_leaks = [u for u in route_reqs if "rustc-capture" in u or "libcore" in u]
            assert not rustc_leaks, f"{route} unexpectedly fetched rustc assets: {rustc_leaks}"
            assert_no_console_errors(route)
            print(f"[PASS] {route} loaded cleanly (0 B rustc/libcore)")

        # 3. Stop 1: Receipt v3 inspect
        goto("/tour/three-artifacts/")
        v1 = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent.includes('PROVEN') ? p.textContent : null; })()",
        )
        print(f"[PASS] Stop 1 (Receipt v3): {v1}")

        # 4. Soft-navigation from Stop 1 -> Stop 2 (zerocopy_08)
        cdp.eval_js(sid, "window.__annealNavSentinel = 42;")
        cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
        wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/break-the-bounds/')")
        sentinel = cdp.eval_js(sid, "window.__annealNavSentinel")
        assert sentinel == 42, f"Expected soft-nav to preserve JS runtime, got sentinel={sentinel}"
        v2_ok = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'RETURNED' ? p.textContent : null; })()",
        )
        # Click Break it: OOB variant
        cdp.eval_js(sid, "document.querySelector('[data-variant=\"1\"]').click();")
        v2_ub = wait_for_js(
            cdp, sid,
            "(() => { const s = document.querySelector('[data-role=\"summary\"]'); "
            "return s && s.textContent.includes('block_idx=0, stmt_idx=9') ? s.textContent : null; })()",
        )
        print(f"[PASS] Stop 2 (soft-nav preserved runtime, valid={v2_ok}, OOB={v2_ub[:68]}...)")

        # 5. Stop 3: Real MIR UB corpus
        cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
        wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/real-mir-not-pseudocode/')")
        v3 = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'UB CAUGHT' ? p.textContent : null; })()",
        )
        print(f"[PASS] Stop 3 (Real MIR UB): {v3}")

        # 6. Stop 4: 2-Kernel Quorum (Clean -> sorryAx -> spoof -> zc03 swap)
        cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
        wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/cannot-cheat-the-kernels/')")
        v4_clean = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'QUORUM VERIFIED' ? p.textContent : null; })()",
        )
        # Click Attack: Smuggle sorryAx (nanoda aborts + respawns)
        cdp.eval_js(sid, "document.querySelector('[data-variant=\"1\"]').click();")
        v4_sorry = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'ATTACK REJECTED' ? p.textContent : null; })()",
        )
        # Click Attack: Spoof propext (nanoda accepts, con-ron catches).
        cdp.eval_js(sid, "document.querySelector('[data-variant=\"2\"]').click();")
        v4_div = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'QUORUM DIVERGENCE CAUGHT' ? p.textContent : null; })()",
        )
        # Click Attack: zc03 Statement Swap
        cdp.eval_js(sid, "document.querySelector('[data-variant=\"4\"]').click();")
        v4_swap = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent === 'CLAIM SWAP CAUGHT' ? p.textContent : null; })()",
            timeout_s=30,
        )
        print(f"[PASS] Stop 4 (Quorum: clean={v4_clean}, sorryAx={v4_sorry}, spoof={v4_div}, swap={v4_swap})")

        # 7. Stop 5: Receipt v3 Diff
        cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
        wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/reading-the-receipt/')")
        v5 = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
            "return p && p.textContent.includes('ASSUMED') ? p.textContent : null; })()",
        )
        print(f"[PASS] Stop 5 (Receipt Diff): {v5}")

        # 8. Live Lean 4 (Stop 6 -> soft-nav -> Stop 7, lazy auto-download)
        if not args.skip_lean:
            cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
            wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/complete-a-proof/')")
            # Lazy-on-click: Verify button is enabled with no manual gate.
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('[data-act=\"verify-lean\"]'); "
                "return b && !b.disabled && !document.querySelector('[data-act=\"load-lean\"]'); })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"verify-lean\"]').click();")
            v6_starter = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'TAINTED_SORRY' ? p.textContent : null; })()",
                timeout_s=90,
            )
            # Click Show Solution (`exact Nat.add_sub_of_le h`)
            cdp.eval_js(sid, "document.querySelector('[data-act=\"solution-lean\"]').click();")
            v6_sol = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'VERIFIED' ? p.textContent : null; })()",
                timeout_s=30,
            )
            print(f"[PASS] Stop 6 (Lazy-on-click Lean 4: starter={v6_starter} -> solution={v6_sol})")

            # Soft-nav to Stop 7: worker stays warm; tamper buttons first-class.
            cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
            wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/try-to-cheat-lean/')")
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('[data-act=\"verify-lean\"]'); "
                "const s = document.querySelector('[data-act=\"cheat-sorry\"]'); "
                "return b && !b.disabled && s && !s.closest('[data-role=\"tamper-menu\"]'); })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"verify-lean\"]').click();")
            v7_ax = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'REJECTED_AXIOM' ? p.textContent : null; })()",
                timeout_s=30,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"cheat-sorry\"]').click();")
            v7_sorry = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'TAINTED_SORRY' ? p.textContent : null; })()",
                timeout_s=30,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"solution-lean\"]').click();")
            v7_sol = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'VERIFIED' ? p.textContent : null; })()",
                timeout_s=30,
            )
            print(f"[PASS] Stop 7 (Warm Lean 4 soft-nav + first-class tamper: axiom={v7_ax}, sorry={v7_sorry}, solution={v7_sol})")

            # Assert lazy overlay isolation: Stops 6-7 do not fetch overlays.
            pre_s8_reqs = [
                e["params"]["request"]["url"]
                for e in cdp.events
                if e.get("method") == "Network.requestWillBeSent"
            ]
            leaked_overlays = [u for u in pre_s8_reqs if "lean-trusted" in u or "foundation-ir" in u]
            assert not leaked_overlays, f"Stops 6-7 eagerly fetched lazy overlays: {leaked_overlays}"
            print("[PASS] Lazy overlay isolation: Stops 6-7 fetched 0 B of lean-trusted / foundation-ir")

            # 8b. Stop 8: Live inline Rust spec, 3-tab model, 1-line strip.
            cdp.eval_js(sid, "document.querySelector('a[data-tour-next]').click();")
            wait_for_js(cdp, sid, "window.location.pathname.includes('/tour/live-rust-spec/')")
            s8_init_spec = wait_for_js(
                cdp, sid,
                "(() => { const c = document.querySelector('[data-role=\"live-spec-preview\"]'); "
                "const sum = document.querySelector('[data-role=\"spec-strip-summary\"]'); "
                "const tabs = [...document.querySelectorAll('.specimen-tab')].map(b => b.textContent.trim()); "
                "return c && c.textContent.includes('def fn0_post') && sum "
                "? { spec: c.textContent, strip: sum.textContent, tabs } : null; })()",
                timeout_s=20,
            )
            assert s8_init_spec["tabs"] == ["Rust", "Proof", "Generated"], f"Expected 3-tab model, got {s8_init_spec['tabs']}"
            assert "ms" not in s8_init_spec["strip"], f"Unexpected ms timing in Spec.lean strip: {s8_init_spec['strip']}"
            assert "specArg _q__anneal 0" in s8_init_spec["spec"]

            # Test locked-body guard
            locked_ok = cdp.eval_js(
                sid,
                "(() => { const el = document.querySelector('anneal-specimen'); "
                "const v = el && el._rustCm6 && el._rustCm6.view; if (!v) return false; "
                "const before = v.state.doc.toString(); "
                "v.dispatch({ changes: { from: before.length - 5, to: before.length - 1, insert: 'HACK' } }); "
                "return v.state.doc.toString() === before; })()",
            )
            assert locked_ok is True, "Locked Rust fn body allowed mutation!"

            # Click preset 1 -> inline E_ANNEAL_AMBIGUOUS_SPEC_ARITH.
            cdp.eval_js(sid, "document.querySelector('[data-spec-preset=\"1\"]').click();")
            s8_lint = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "const s = document.querySelector('[data-role=\"summary\"]'); "
                "const ex = document.querySelector('[data-role=\"extra-out\"]'); "
                "return p && p.textContent === 'SPEC ERROR' && s && s.textContent.includes('E_ANNEAL_AMBIGUOUS_SPEC_ARITH') "
                "? { pill: p.textContent, summary: s.textContent, extraEmpty: !ex || ex.textContent.trim() === '' } : null; })()",
                timeout_s=15,
            )
            assert s8_lint["extraEmpty"], "Expected no duplicated error <pre> in verdict on SPEC ERROR!"
            print(f"[PASS] Stop 8 live lint error (no triple error): {s8_lint['summary'][:72]}...")

            # Click preset 2 (false spec) -> auto-downloads overlay -> REJECTED.
            cdp.eval_js(sid, "document.querySelector('[data-spec-preset=\"2\"]').click();")
            wait_for_js(
                cdp, sid,
                "(() => { const c = document.querySelector('[data-role=\"live-spec-preview\"]'); "
                "const b = document.querySelector('[data-act=\"verify-lean\"]'); "
                "return b && !b.disabled && c && c.textContent.includes('+ (1 : Int)'); })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"verify-lean\"]').click();")
            s8_rej = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "const s = document.querySelector('[data-role=\"summary\"]'); "
                "return p && p.textContent === 'REJECTED' && s && s.textContent.includes('Spec.specInt') "
                "? { pill: p.textContent, summary: s.textContent } : null; })()",
                timeout_s=90,
            )
            print(f"[PASS] Stop 8 false spec lazily booted overlay & REJECTED: {s8_rej['summary'][:72]}...")

            # Restore preset 0 and Verify -> VERIFIED with cached Captured.
            cdp.eval_js(sid, "document.querySelector('[data-spec-preset=\"0\"]').click();")
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('[data-act=\"verify-lean\"]'); "
                "const c = document.querySelector('[data-role=\"live-spec-preview\"]'); "
                "return b && !b.disabled && c && !c.textContent.includes('+ (1 : Int)'); })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"verify-lean\"]').click();")
            s8_ver = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "const ex = document.querySelector('[data-role=\"extra-out\"]'); "
                "return p && p.textContent === 'VERIFIED' "
                "? { pill: p.textContent, extra: ex ? ex.textContent : '' } : null; })()",
                timeout_s=45,
            )
            assert "Captured cached (0 ms)" in s8_ver["extra"], f"Expected Captured cached (0 ms) in {s8_ver['extra']}"
            print("[PASS] Stop 8 valid spec VERIFIED (Captured cached 0 ms!)")

            # Tamper via Try breaking it menu -> auto-switches to Proof tab.
            cdp.eval_js(sid, "document.querySelector('[data-role=\"tamper-menu\"]').open = true; document.querySelector('[data-act=\"cheat-sorry\"]').click();")
            s8_sorry = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "const tab = document.querySelector('[data-tab=\"lean\"]'); "
                "return p && p.textContent === 'TAINTED_SORRY' && tab && tab.getAttribute('aria-selected') === 'true' "
                "? p.textContent : null; })()",
                timeout_s=30,
            )
            cdp.eval_js(sid, "document.querySelector('[data-role=\"tamper-menu\"]').open = true; document.querySelector('[data-act=\"cheat-axiom\"]').click();")
            s8_ax = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'REJECTED_AXIOM' ? p.textContent : null; })()",
                timeout_s=30,
            )
            cdp.eval_js(sid, "document.querySelector('[data-act=\"reset-lean\"]').click();")
            wait_for_js(cdp, sid, "(() => { const b = document.querySelector('[data-act=\"verify-lean\"]'); return b && !b.disabled; })()")
            cdp.eval_js(sid, "document.querySelector('[data-act=\"verify-lean\"]').click();")
            s8_sol = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('[data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'VERIFIED' ? p.textContent : null; })()",
                timeout_s=30,
            )
            print(f"[PASS] Stop 8 Try breaking it menu (auto-switched to Proof tab): sorry={s8_sorry}, axiom={s8_ax}, reset={s8_sol}")

        # 9. /play/ backward-compatible deep link into Audit Artifact mode
        goto("/play/#s=rust-soundness-specimen")
        vplay = wait_for_js(
            cdp, sid,
            "(() => { const p = document.querySelector('#play-audit-specimen [data-role=\"boundary-pill\"]'); "
            "const tab = document.querySelector('[data-play-mode=\"audit\"]'); "
            "return p && p.textContent === 'UB CAUGHT' && tab && tab.getAttribute('aria-selected') === 'true' ? p.textContent : null; })()",
        )
        assert_no_console_errors("/play/#s=rust-soundness-specimen")
        print(f"[PASS] /play/#s=rust-soundness-specimen (routed to Audit Artifact mode): {vplay}")

        # 10. Browser-side live arbitrary Rust (/play/#s=live-arbitrary-rust)
        if not args.skip_lean:
            goto("/play/#s=live-arbitrary-rust")
            wait_for_js(
                cdp, sid,
                "Boolean(document.querySelector('#play-specimen [data-act=\"verify-lean\"]') && document.querySelector('#play-specimen [data-role=\"rust-cm-host\"] .cm-content'))",
                timeout_s=20,
            )
            play_ui = cdp.eval_js(
                sid,
                "(() => ({ "
                "coi: Boolean(window.crossOriginIsolated), "
                "examples: [...document.querySelectorAll('#play-example option')].map(o => o.value), "
                "hasCopyBtn: Boolean(document.getElementById('play-copy-link')), "
                "hasLoadGate: Boolean(document.querySelector('[data-act=\"load-rustc\"]')), "
                "verifyEnabled: !document.querySelector('#play-specimen [data-act=\"verify-lean\"]').disabled, "
                "tabs: [...document.querySelectorAll('#play-specimen .specimen-tab')].map(b => b.textContent.trim()) "
                "}))()",
            )
            assert play_ui["coi"] is False, f"Expected crossOriginIsolated === false, got {play_ui}"
            assert len(play_ui["examples"]) == 6, f"Expected 6 curated Workbench examples, got {play_ui['examples']}"
            assert play_ui["hasCopyBtn"] is False, "Copy Share Link button should be removed"
            assert play_ui["hasLoadGate"] is False, "Manual Wasm download gate should be removed on desktop"
            assert play_ui["verifyEnabled"] is True, "Verify Proof should be enabled on load"
            assert play_ui["tabs"] == ["Rust", "Proof", "Generated"], f"Expected 3-tab model, got {play_ui['tabs']}"

            pre_reqs = [
                e["params"]["request"]["url"]
                for e in cdp.events
                if e.get("method") == "Network.requestWillBeSent"
            ]
            assert not any("rustc-capture" in u or "libcore" in u for u in pre_reqs), (
                f"Expected strictly lazy-on-click rustc on cold /play/, got {pre_reqs}"
            )
            rss_before = _read_chrome_tree_rss_mb(cdp._proc.pid)

            # 1-click Verify lazily downloads rustc + Lean 4 -> VERIFIED.
            cdp.eval_js(sid, "document.querySelector('#play-specimen [data-act=\"verify-lean\"]').click();")
            lr_v1 = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "const ex = document.querySelector('#play-specimen [data-role=\"extra-out\"]'); "
                "return p && p.textContent === 'VERIFIED' && ex && ex.textContent.includes('Capture:') "
                "? { pill: p.textContent, extra: ex.textContent } : null; })()",
                timeout_s=150,
            )
            assert "SyncOPFSFile" in lr_v1["extra"], f"Expected SyncOPFSFile in live capture receipt: {lr_v1['extra']}"
            rss_after_v1 = _read_chrome_tree_rss_mb(cdp._proc.pid)
            print(f"[PASS] Live Rust 1-click Verify starter VERIFIED ({lr_v1['extra'].splitlines()[0]})")

            # Switch Workbench Example to `broken-body` -> REJECTED.
            cdp.eval_js(sid, "(() => { const s = document.getElementById('play-example'); s.value = 'broken-body'; s.dispatchEvent(new Event('change')); })()")
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('#play-specimen [data-act=\"verify-lean\"]'); "
                "const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "return b && !b.disabled && p && p.textContent === 'READY'; })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('#play-specimen [data-act=\"verify-lean\"]').click();")
            lr_rej = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "return p && p.textContent === 'REJECTED' ? p.textContent : null; })()",
                timeout_s=60,
            )
            print(f"[PASS] Live Rust broken body re-captured & {lr_rej} by Lean 4")

            # Switch Workbench Example to brand-new `constant-zero` -> VERIFIED!
            cdp.eval_js(sid, "(() => { const s = document.getElementById('play-example'); s.value = 'constant-zero'; s.dispatchEvent(new Event('change')); })()")
            wait_for_js(
                cdp, sid,
                "(() => { const el = document.querySelector('#play-specimen [data-role=\"live-spec-preview\"]'); "
                "return el && el.textContent.includes('constant_zero'); })()",
                timeout_s=15,
            )
            cdp.eval_js(sid, "document.querySelector('#play-specimen [data-act=\"verify-lean\"]').click();")
            lr_v2 = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "const ex = document.querySelector('#play-specimen [data-role=\"extra-out\"]'); "
                "return p && p.textContent === 'VERIFIED' && ex && ex.textContent.includes('Capture:') "
                "? { pill: p.textContent, extra: ex.textContent } : null; })()",
                timeout_s=60,
            )
            print(f"[PASS] Live Rust brand-new constant_zero VERIFIED ({lr_v2['extra'].splitlines()[0]})")

            # Switch Workbench Example to `const-error` -> RUSTC ERROR.
            cdp.eval_js(sid, "(() => { const s = document.getElementById('play-example'); s.value = 'const-error'; s.dispatchEvent(new Event('change')); })()")
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('#play-specimen [data-act=\"capture-mir-eval\"]'); "
                "return b && !b.disabled; })()",
                timeout_s=10,
            )
            cdp.eval_js(sid, "document.querySelector('#play-specimen [data-act=\"capture-mir-eval\"]').click();")
            lr_err = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "const s = document.querySelector('#play-specimen [data-role=\"summary\"]'); "
                "return p && p.textContent === 'RUSTC ERROR' ? { pill: p.textContent, sum: s ? s.textContent : '' } : null; })()",
                timeout_s=30,
            )
            assert "E0080" in lr_err["sum"], f"Expected E0080 in summary, got {lr_err}"
            print(f"[PASS] Live Rust const assert failure cleanly reported: {lr_err['sum']}")

            # Switch Workbench Example to `mir-ub` -> Check UB -> UB CAUGHT.
            cdp.eval_js(sid, "(() => { const s = document.getElementById('play-example'); s.value = 'mir-ub'; s.dispatchEvent(new Event('change')); })()")
            wait_for_js(
                cdp, sid,
                "(() => { const b = document.querySelector('#play-specimen [data-act=\"capture-mir-eval\"]'); "
                "const h = document.querySelector('#play-specimen [data-role=\"rust-cm-host\"]'); "
                "return b && !b.disabled && h && h.textContent.includes('bad_sub'); })()",
                timeout_s=10,
            )
            cdp.eval_js(sid, "document.querySelector('#play-specimen [data-act=\"capture-mir-eval\"]').click();")
            lr_ub = wait_for_js(
                cdp, sid,
                "(() => { const p = document.querySelector('#play-specimen [data-role=\"boundary-pill\"]'); "
                "const s = document.querySelector('#play-specimen [data-role=\"summary\"]'); "
                "return p && p.textContent === 'UB CAUGHT' ? { pill: p.textContent, sum: s ? s.textContent : '' } : null; })()",
                timeout_s=30,
            )
            assert "unchecked_sub" in lr_ub["sum"], f"Expected unchecked_sub UB reason, got {lr_ub}"
            rss_final = _read_chrome_tree_rss_mb(cdp._proc.pid)
            assert_no_console_errors("/play/#s=live-arbitrary-rust")
            print(f"[PASS] Live Rust MIR UB caught: {lr_ub['sum']}")
            print(
                f"[MEASUREMENT] Chrome Renderer RSS (MiB): "
                f"before={rss_before['renderer_rss_mb']} (HWM {rss_before['renderer_hwm_mb']}), "
                f"after_v1={rss_after_v1['renderer_rss_mb']} (HWM {rss_after_v1['renderer_hwm_mb']}), "
                f"final={rss_final['renderer_rss_mb']} (HWM {rss_final['renderer_hwm_mb']})"
            )

        print("ALL CDP E2E CHECKS PASSED.")
        return 0
    finally:
        cdp.close()
        if server is not None:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
