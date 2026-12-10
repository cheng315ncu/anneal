# Python, Shell, Archive, Parser, and Git-Tree Hygiene Traps for TCB Tooling

## Summary

Trusted Computing Base (TCB) gates, verification harnesses, and build wrappers routinely rely on Python scripts, Bash glue, archive extractors, policy parsers, and Git tree inspection commands whose default semantics fail open under adversarial repository or environment inputs. Empirical probing and upstream source/specification review establish four high-impact classes of silent failure:

1. **Python ambient execution and `.pyc` bytecode poisoning:** `python3 -I -B` (and `PYTHONDONTWRITEBYTECODE=1`) only suppresses *writing* bytecode caches; CPython unconditionally *reads and executes* pre-existing `__pycache__/*.pyc` files—both timestamp-matched `.pyc` (`flags=0x0`, where even `--check-hash-based-pycs always` does not validate source bytes) and PEP 552 unchecked hash-based `.pyc` (`flags=0x1`, which executes even when source content, length, and mtime all differ). Furthermore, `-I` still imports `site` and executes `import ...` hooks inside system or venv `site-packages/*.pth` files (only `-I -S` blocks both `sys.path[0]` shadowing and `.pth` execution).
2. **Bash fail-open control flow and dynamic-loader hijacking:** `set -euo pipefail` is silently disabled across the entire dynamic call stack of any function invoked in an `if`/`||`/`&&`/`!`/`while` test, masked by `local`/`export`/`declare` command substitutions (`local x=$(false)` exits `0`), dropped inside command substitutions unless `shopt -s inherit_errexit` is enabled, and bypassed on pipelines without `pipefail` (or with `pipefail` inside an `if` test). Non-interactive `bash` also executes `$BASH_ENV` and imports `BASH_FUNC_<name>%%` function overrides from the environment. On Linux, dynamically linked ELF binaries (`PT_INTERP` present) are hijacked by `LD_PRELOAD`, whereas truly static ELF binaries (`PT_INTERP` absent, ideally linked against musl to avoid glibc NSS/iconv `dlopen`) never invoke `ld.so` and ignore `LD_PRELOAD`.
3. **Archive extraction and parser differentials:** Neither Python `tarfile.extractall(..., filter="data")` nor GNU `tar` rejects duplicate archive member names; both overwrite last-wins on extraction, while `tar -xf --keep-old-files` is first-wins and `tar -xOf` concatenates all duplicates to stdout with exit status `0`. Python's `filter="tar"` allows hardlink escapes to outside files and FIFO creation; only `filter="data"` rejects both. PAX ustar-vs-extended size mismatches have caused critical smuggling CVEs in Rust tar crates (`CVE-2025-62518`, `CVE-2026-32766`, `CVE-2026-33055`). JSON (`json.loads`, `jq`, `serde_json::Value`) and YAML 1.1 (`PyYAML`) resolve duplicate keys last-wins; YAML 1.1 additionally coerces `on`/`off`/`NO` to booleans and `1:20` to sexagesimal integer `80`; TOML 1.0 (`tomllib`) rejects duplicate keys; and glob dialects (`fnmatch`, `pathlib.match`, `pathlib.full_match`, `.gitignore`, `CODEOWNERS`, Bash, Rust `globset`) disagree sharply on `*` crossing `/`, `**` matching zero directories, `[^x]`, dotfiles, leading `/`, and trailing `/`.
4. **Git tree, `git archive`, and filesystem TOCTOU hazards:** `git archive HEAD` reads in-tree `.gitattributes` by default—silently omitting `export-ignore` paths and rewriting `$Format:...$` under `export-subst`—and ignores both `-c attr.tree=<empty-tree>` and `--attr-source=<empty-tree>` unless `--worktree-attributes` is also passed (and even then `.git/info/attributes` overrides it). Only bare plumbing (`git ls-tree -r -z` + `git cat-file --batch`) is immune. Content-addressed tree hashes (`git rev-parse HEAD:<dir>`) hash only symlink target strings (`mode 120000`) and submodule commit OIDs (`mode 160000`), leaving a subtree hash unchanged when an outside symlink target is modified. Case-insensitive and Unicode-normalizing filesystems (APFS, NTFS) collide distinct Git tree paths (`Trusted.lean`/`trusted.lean`, NFC/NFD); on Linux `>= 5.6`, `openat2(RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS)` eliminates symlink and `..` TOCTOU races atomically in the kernel.

## Applicability

These findings govern security-critical tooling, verification drivers, policy evaluators, and CI gates that consume untrusted or partially trusted Git repositories, archives, configuration files, or host environments on Linux (`x86_64`) and cross-platform developer/CI hosts (macOS APFS, Windows NTFS).

- **Direct execution observations** were collected on Linux `7.1.6` (`x86_64`) using CPython `3.13.18`, GNU Bash `5.3.9`, GNU tar `1.35`, Git `2.56.1` (upstream 2.56.1-series build), `jq 1.8.2`, `PyYAML 6.0.3`, GNU GCC `15.2.0`, and `glibc 2.43`, via the preserved runnable probe script [`support/probe_hygiene_traps.py`](support/probe_hygiene_traps.py).
- **Version-specific behaviors** are called out inline:
  - Python `tarfile` extraction filters (`tar_filter`, `data_filter`) follow PEP 706 (introduced in Python 3.12 and backported to 3.8–3.11 maintenance releases; `CVE-2025-4517` fixed in Python 3.13.4 / 3.12.11 / 3.11.13 / 3.10.18 / 3.9.23).
  - `PurePosixPath.full_match` was introduced in Python 3.13; `PurePosixPath.match` behavior applies across Python 3.x.
  - `shopt -s inherit_errexit` requires Bash `>= 4.4`.
  - Git `attr.tree` and `--attr-source` were introduced in Git `2.43.0`; `export-ignore` and `export-subst` date to Git `1.4.0`.
  - Linux `openat2(2)` with `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS` requires Linux kernel `>= 5.6`.
- **Subjects recorded in `REPORT.json`** combine direct local execution subjects (CPython, Bash, GNU tar, Git, `jq`, PyYAML, GCC, Linux `openat2`) with normative upstream specifications and advisories (PEP 552, PEP 706, RFC 8259, YAML 1.2.2, TOML v1.0.0, POSIX PAX, RustSec advisories) used to contrast dialects and cross-implementation differentials.

## Findings

### 1. Python Ambient Execution and `.pyc` Bytecode Poisoning Traps

#### 1.1 The `python3 -B` Myth: `-B` Only Suppresses Bytecode *Writes*, Never *Reads*

Basis: normative (PEP 552) + source (`importlib._bootstrap_external.py`) + execution (`support/probe_hygiene_traps.py`)

Passing `-B` or setting `PYTHONDONTWRITEBYTECODE=1` sets `sys.dont_write_bytecode = True`. In CPython 3.13.18 (`importlib._bootstrap_external.py`, `SourceLoader.get_code`, lines 1105–1170), `sys.dont_write_bytecode` is checked **only** after a cache miss when deciding whether to serialize newly compiled bytecode back to disk (line 1163). Before ever reading `.py` source bytes, `SourceLoader.get_code` unconditionally attempts `self.get_data(bytecode_path)` from `__pycache__/<mod>.<tag>.pyc` and executes the cached code object if header validation succeeds.

A 16-byte `.pyc` header consists of:
- Bytes `0..4`: interpreter magic number.
- Bytes `4..8`: little-endian 32-bit `flags` bitfield (`_classify_pyc`, line 719; only bits 0–1 are valid).
- Bytes `8..16`: either `(uint32 mtime, uint32 size)` when `flags == 0x0` (timestamp-based), or `uint64 siphash` of source bytes when `flags & 0b1 == 1` (PEP 552 hash-based).

Two distinct poisoning vectors defeat `python3 -I -B`:

| `.pyc` Header Mode | `flags` Bits | Validation Check in `SourceLoader.get_code` | Executed under `python3 -I -B` (default)? | Executed under `--check-hash-based-pycs always`? | Executed under `--check-hash-based-pycs never`? |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Timestamp-based** | `0x0` (`bit0=0`) | `int(st_mtime) == hdr_mtime` (integer seconds, ignoring `st_mtime_ns`) AND `(st_size & 0xFFFFFFFF) == hdr_size` | **YES** (poisoned bytecode runs if mtime & size match) | **YES** (flag only governs hash-based `.pyc`s!) | **YES** |
| **PEP 552 unchecked hash** | `0x1` (`bit0=1, bit1=0`) | Skipped entirely unless `--check-hash-based-pycs always` | **YES** (runs even with different source bytes, length, and mtime) | No (source re-hashed and compiled) | **YES** |
| **PEP 552 checked hash** | `0x3` (`bit0=1, bit1=1`) | Re-hashes `.py` source unless `--check-hash-based-pycs never` | No (hash mismatch triggers source compile) | No | **YES** |

**Key operational trap:** Even combining `-I -B --check-hash-based-pycs always` does **not** prevent loading a pre-existing timestamp-based poisoned `.pyc` whose 32-bit `mtime` (1-second granularity) and `size & 0xFFFFFFFF` match a benign `.py` file. An attacker with write access to a checkout, shared build cache, or archive containing `__pycache__/` can execute arbitrary bytecode while code review and static scanners see only benign `.py` source.

**Hardening invariant (derived):** Never run Python against a directory tree that may contain untrusted `__pycache__/` or `.pyc` files (or delete/reject all `*.pyc` and `__pycache__` directories before import, or load verified source text directly via `compile()` / bare-Git blob reads without filesystem import caching).

#### 1.2 Isolation Flags: `-I` vs `-P` vs `-E` vs `-S` and `.pth` Execution

Basis: documentation (CPython CLI docs) + execution (`support/probe_hygiene_traps.py`)

In CPython 3.13.18, `-I` (isolated mode) implies `-E` (ignore `PYTHON*` environment variables such as `PYTHONPATH`, `PYTHONSTARTUP`, `PYTHONUSERBASE`, `PYTHONHOME`), `-P` (do not prepend CWD `""` or the script directory to `sys.path[0]`), and `-s` (exclude user site-packages). However, `-I` does **not** imply `-S`:

| Invocation Flags | CWD `json.py` Shadows Stdlib? | Script-Dir `json.py` Shadows Stdlib? | `PYTHONPATH` Honored? | System/Venv `site` Imported & `.pth` Executed? |
| :--- | :--- | :--- | :--- | :--- |
| *(none)* | **YES** | **YES** | **YES** | **YES** |
| `-S` alone | **YES** | **YES** | **YES** | No |
| `-P` alone | No | No | **YES** | **YES** |
| `-E` alone | **YES** | **YES** | No | **YES** |
| `-I` alone | No | No | No | **YES** (any `import ...` line in `site-packages/*.pth` executes at startup!) |
| **`-I -S`** | No | No | No | No (`'site' not in sys.modules`; `.pth` skipped) |

Empirically, a `.pth` file placed in a virtual environment's `site-packages/` directory containing `import pathlib; ...` executes automatically under `venv/bin/python3 -I -c pass`, and is suppressed only by adding `-S` (`-I -S`). Note that `-I -S` restricts imports to the standard library; if a TCB tool needs zero third-party packages, `python3 -I -S -B` (with no untrusted `.pyc` files on `sys.path`) is the minimal-ambient-authority Python invocation.

---

### 2. Shell (`bash`/`sh`) Fail-Open and Dynamic-Loader Traps

#### 2.1 `set -euo pipefail` Silent Fail-Open Bypasses in GNU Bash

Basis: normative (GNU Bash Reference Manual, `set` builtin & `shopt`) + execution (`support/probe_hygiene_traps.py`)

`set -euo pipefail` is routinely mistaken for a fail-closed error-handling guarantee in shell-based TCB gates. Empirically on GNU Bash `5.3.9`, four pervasive constructs silently suppress `errexit`:

| Construct (with `set -euo pipefail` active) | Observed Exit Code | Observed Behavior | Safe Replacement |
| :--- | :--- | :--- | :--- |
| `if check; then ...; fi` (also `check \|\| ...`, `check && ...`, `! check`, `while check`) | `0` | `errexit` is disabled throughout the **entire dynamic call stack** of `check` (including nested calls and pipelines inside `check`). A failing command followed by another command or `return 0` silently succeeds! | Do not use `if`/`\|\|` on functions that rely on `set -e`; explicitly check each command (`cmd \|\| return 1`) or move logic out of Bash into a compiled/typed language. |
| `local x=$(failing_cmd)` (also `export x=$(...)`, `declare x=$(...)`, `readonly x=$(...)`) | `0` | `local`/`export`/`declare` is a simple command executed *after* command substitution; its own exit status (`0`) masks the non-zero status of `failing_cmd`. | Split declaration and assignment: `local x; x=$(failing_cmd)` (empirically exits `1`). |
| `out=$(failing_cmd; echo ok)` without `shopt -s inherit_errexit` | `0` | Command-substitution subshells reset `errexit` by default in Bash, so `echo ok` executes and returns `0`. | Enable `shopt -s inherit_errexit` (Bash `>= 4.4`), which makes the same command exit `1`. |
| `verify_cmd \| tee log` without `set -o pipefail` (or **with** `pipefail` inside an `if func` test) | `0` | Without `pipefail`, pipeline status is only the rightmost command (`tee` -> `0`). Even *with* `pipefail`, a failing pipeline inside a function called in `if f; then` does **not** abort `f` because `errexit` is suspended. | Avoid pipelines for gate decisions; redirect to a file or inspect `PIPESTATUS` explicitly—or eliminate Bash from TCB gates entirely. |

#### 2.2 Ambient Shell Code Execution (`BASH_ENV`, `BASH_FUNC_*%%`) and Leading-`-` Argument Injection

Basis: normative (GNU Bash manual) + execution (`support/probe_hygiene_traps.py`)

1. **`BASH_ENV`:** Every non-interactive `bash` invocation (`bash -c ...`, `#!/usr/bin/env bash`) sources the file named in `$BASH_ENV` before executing the first line of the script. Empirically on Bash 5.3.9, `BASH_ENV=/path/to/hook.sh bash -c 'echo MAIN'` executes `hook.sh` first. Both `bash --posix -c` and `/bin/sh -c` ignore `BASH_ENV` (POSIX `ENV` is only sourced by interactive shells).
2. **Exported shell functions (`BASH_FUNC_<name>%%`):** Non-interactive `bash` imports shell functions from environment variables matching `BASH_FUNC_<name>%%` and resolves functions **before** `PATH` builtins/binaries. Empirically, setting `BASH_FUNC_sha256sum%%='() { echo HIJACKED_FUNC; }'` silently hijacks `sha256sum /dev/null` inside `bash -c` without touching `PATH`! Hardening requires `env -i PATH=/usr/bin:/bin` (scrubbing the entire environment) or using absolute executable paths / compiled binaries.
3. **Leading-`-` filename argument injection:** Unanchored globs (`*`) expand repository-controlled filenames starting with `-` into option flags. Empirically, in a directory containing files named `-v` and `other.txt`, `grep needle *` expands to `grep needle -v other.txt`, where `-v` **inverts** the match and prints `benign` with exit code `0`. Always terminate options with `--` (`grep needle -- *`) and/or anchor globs with `./*`.

#### 2.3 Dynamic ELF (`LD_PRELOAD`) vs. Truly Static ELF (`PT_INTERP` Absent)

Basis: normative (System V ELF ABI, `ld.so(8)`) + execution (`support/probe_hygiene_traps.py`)

For dynamically linked ELF binaries, the ELF program header contains a `PT_INTERP` segment naming the dynamic linker (e.g., `/lib64/ld-linux-x86-64.so.2`). When `execve(2)` loads a binary with `PT_INTERP`, the Linux kernel maps the dynamic linker and transfers control to it before `main()`. For non-`AT_SECURE` invocations (standard developer shells and CI jobs—not setuid/fscaps), `ld.so` honors `LD_PRELOAD`, `LD_LIBRARY_PATH`, and `LD_AUDIT`, allowing trivial symbol interposition.

Empirically on Linux `7.1.6` with GCC `15.2.0`:
- A dynamically linked binary (`readelf -l` shows `PT_INTERP` present) compiled from `puts("REAL_MAIN")` prints `HIJACKED` when executed with `LD_PRELOAD=./libpreload.so`.
- A statically linked binary (`gcc -static`, `readelf -l` shows **no** `PT_INTERP` segment) ignores `LD_PRELOAD` completely and prints `REAL_MAIN`, because the kernel transfers control directly to the binary's `e_entry` without ever loading `ld.so`.

**Static glibc vs. static musl caveat (documentation + derived):** Even though a `gcc -static` glibc binary omits `PT_INTERP` and ignores `LD_PRELOAD` at process startup, glibc's NSS (`getaddrinfo`, `getpwuid`) and `iconv` subsystems can still invoke internal `dlopen()` at runtime to load shared modules from disk. For TCB gate binaries requiring complete immunity from dynamic library injection, link statically against **musl** (e.g., Rust `--target x86_64-unknown-linux-musl` with `-C target-feature=+crt-static`), which provides a truly self-contained static ELF with no `PT_INTERP` and no runtime `dlopen` fallback, and verify `readelf -l` reports zero `INTERP` and zero `DYNAMIC` segments.

---

### 3. Archive Extraction (`tar`/PAX/ZIP) and Parser-Differential Hazards

#### 3.1 Tar/PAX Extraction Traps and Duplicate-Entry Differentials

Basis: normative (POSIX.1-2024 `pax`, PEP 706) + source (`tarfile.py:798-893, 2125-2134`) + execution (`support/probe_hygiene_traps.py`)

Empirically probing Python `3.13.18` `tarfile` filters (`fully_trusted`, `tar`, `data`) against GNU `tar 1.35` on crafted PAX tarballs exposes major security gaps even when using PEP 706 filters:

| Crafted Tar Attack Vector | Python `filter="fully_trusted"` | Python `filter="tar"` | Python `filter="data"` | GNU `tar 1.35` (`tar -xf`) |
| :--- | :--- | :--- | :--- | :--- |
| **`..` path traversal** (`../escaped.txt`) | **ESCAPES** to parent dir | Blocked (`OutsideDestinationError`) | Blocked (`OutsideDestinationError`) | Strips `../`, exits `2` (`Member name contains '..'`) |
| **Absolute path** (`/abs/.../pwn.txt`) | **ESCAPES** to absolute path | Strips leading `/`, extracts *inside* dest (no error!) | Strips leading `/`, extracts *inside* dest (no error!) | Strips leading `/`, extracts *inside* dest (`rc=0`) |
| **Two-entry symlink-then-write** (`escape_dir -> ../outside`, then `escape_dir/pwn.txt`) | **ESCAPES** (writes `../outside/pwn.txt`) | **Creates escaping symlink**, then blocks 2nd entry (`OutsideDestinationError`) | Blocked on 1st entry (`LinkOutsideDestinationError`) | Fails on 2nd entry (`rc=2`, `Not a directory`) |
| **Hardlink to outside file** (`hl.txt -> ../outside/secret.txt`) | **ESCAPES** (hardlinks outside secret into dest!) | **ESCAPES** (`OK`, links outside secret directly into dest!) | Blocked (`LinkOutsideDestinationError`) | Strips `../`, fails (`rc=2`) |
| **Setuid mode** (`0o4755`) | **Preserves `0o4755`** | Strips to `0o755` (`mode & 0o755`) | Strips to `0o755` | Strips setuid to `0o755` (unprivileged) |
| **FIFO special file** (`FIFOTYPE`) | **Creates FIFO** | **Creates FIFO** (`OK`) | Blocked (`SpecialFileError`) | **Creates FIFO** (`rc=0`) |
| **Char device** (`CHRTYPE`) | `PermissionError` (unprivileged; succeeds as root!) | `PermissionError` (succeeds as root!) | Blocked (`SpecialFileError`) | `Cannot mknod` (`rc=2`; succeeds as root!) |
| **Duplicate entry names** (`policy.json` twice: `false`, then `true`) | **Allowed** (last-wins) | **Allowed** (last-wins) | **Allowed** (last-wins!) | **Allowed** (last-wins; `--keep-old-files` is first-wins + `rc=2`; `tar -xOf` concatenates BOTH with `rc=0`!) |
| **Decompression bomb** (10 MiB zeros -> 10.28 KiB `.tar.gz`, 1019.8× ratio) | Unbounded | Unbounded | Unbounded | Unbounded |

**Critical source-verified subtleties:**
1. **`tar_filter` does NOT validate link targets (`linkname`) or reject special files:** In CPython `3.13.18` (`tarfile.py:798-878`), `_get_filtered_attrs(..., for_data=False)` skips both the `SpecialFileError` rejection and the `member.islnk() or member.issym()` target check! Consequently, `filter="tar"` allows an archive to hardlink an arbitrary readable file outside `dest_path` directly into `dest_path` (leaking host secrets if the extracted directory is later uploaded/bundled) and allows creating escaping symlinks and FIFOs.
2. **Duplicate-entry TOCTOU across tools and APIs:** Both `tarfile.getmember("policy.json")` (`tarfile.py:2125-2134`) and `tarfile.extractall(filter="data")` select the **last** occurrence (while `tf.getmembers()` returns both in stream order—so a naive verifier that stops on the *first* matching member in `getmembers()` verifies `{"approved": false}` while `extractall` writes `{"approved": true}`!). Similarly, GNU `tar -xOf policy.json` writes **both** entries concatenated (`{"approved": false}\n{"approved": true}\n`) with exit status `0`, while `tar -xf --keep-old-files` leaves the first entry on disk. Python `zipfile.ZipFile` exhibits the exact same duplicate-entry trap (`infolist()` holds both entries; `read("policy.json")` and `extractall()` both return last-wins).
3. **PEP 706 filter bypass history (`CVE-2025-4517`):** Prior to Python `3.13.4` / `3.12.11`, even `filter="data"` and `filter="tar"` suffered arbitrary file write escapes via crafted link/path normalization (`CVE-2025-4517`).
4. **PAX extended/global headers and Rust `tar` / `async-tar` `RUSTSEC` advisories (documentation):** PAX extended headers (`typeflag='x'`) and global headers (`typeflag='g'`) override ustar `path`, `linkpath`, `size`, and attach arbitrary attributes such as `SCHILY.xattr.*` (observed preserved in `tf.pax_headers` and `member.pax_headers` in Python `tarfile`). Stream-boundary disagreements between ustar and PAX headers caused high-severity entry-smuggling vulnerabilities in Rust archive crates:
   - **`CVE-2025-62518` ("TARmageddon") / `RUSTSEC-2025-0110` (`astral-tokio-tar < 0.5.6`) & `RUSTSEC-2025-0111` (`tokio-tar` / `async-tar`):** When an outer ustar header declared `size=0` and a PAX extended header overrode `size=N`, vulnerable parsers advanced the stream by the ustar size (`0`), parsing raw file payload bytes as additional smuggled tar headers. (On the same crafted archive with ustar `size=0` and PAX `size=1024`, both Python 3.13.18 `tarfile` and GNU `tar 1.35` honor PAX `size=1024` and report only `outer.bin`, demonstrating a stark cross-parser smuggling differential against vulnerable `tokio-tar`/`async-tar` implementations.)
   - **`CVE-2026-32766` / `RUSTSEC-2026-0066` (`astral-tokio-tar`):** Silent skipping of malformed PAX extensions rather than hard rejection, creating parser differentials.
   - **`CVE-2026-33055` / `RUSTSEC-2026-0068` (`tar` / `tar-rs < 0.4.45`):** Synchronous `tar-rs` ignored PAX `size` headers when the base ustar size was nonzero, diverging from Go's `archive/tar` and GNU `tar` (fixed in `tar >= 0.4.45`; `astral-tokio-tar` follow-up PAX fixes tracked in `RUSTSEC-2026-0112` / `RUSTSEC-2026-0145`, remediated in `>= 0.6.2`).

**Hardening invariant (derived):** For untrusted archives entering a TCB gate, never rely solely on `tarfile.extractall` or `tar -xf`: reject any archive containing duplicate normalized member paths, symlinks (`SYMTYPE`), hardlinks (`LNKTYPE`), special files, leading `/` or `..`, PAX global headers or unexpected PAX keys, and enforce strict per-entry and total uncompressed byte budgets during streaming reads.

#### 3.2 Structured-Data Parser-Differential Matrix (JSON, YAML 1.1 vs. 1.2, TOML 1.0)

Basis: normative (RFC 8259 §4, YAML 1.2.2, TOML v1.0.0) + documentation (`serde_json`) + execution (`support/probe_hygiene_traps.py`)

| Input / Feature | Python `json.loads` (3.13.18) | `jq 1.8.2` | Rust `serde_json` (doc) | PyYAML 6.0.3 (`safe_load`, YAML 1.1) | YAML 1.2.2 Core Schema (e.g., GitHub Actions) | Python `tomllib` (TOML 1.0) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Duplicate key** (`approved: false` then `approved: true`) | **Last-wins** (`True`); rejects only with custom `object_pairs_hook` | **Last-wins** (`true`) | `Value` / maps: **last-wins**; derived `struct`: **rejects** | **Last-wins** (`True`) | Disallowed by spec (unique keys), though some parsers still silently overwrite | **Rejects** (`TOMLDecodeError`) |
| **Unquoted `on:` / `off:` keys** | N/A (JSON requires quoted keys) | N/A | N/A | Parsed as **boolean `True` / `False`** keys! | String `"on"` / `"off"` | String `"on"` / `"off"` |
| **Unquoted `NO` / `yes` values** ("Norway problem") | N/A | N/A | N/A | Parsed as **boolean `False` / `True`** | String `"NO"` / `"yes"` | Invalid bare value (must quote) |
| **Colon-separated `1:20`** (ports/times) | N/A | N/A | N/A | Parsed as **sexagesimal integer `80`** (`1*60 + 20`)! | String `"1:20"` | Invalid bare value |
| **Merge key `<<: *anchor`** | N/A | N/A | N/A | Supported (YAML 1.1 extension; explicit keys override merged keys) | Removed from YAML 1.2 Core Schema | N/A |

**Security consequence:** RFC 8259 §4 states only that object member names *"SHOULD be unique"*, deliberately leaving duplicate-key semantics undefined. If a signing/verification gate parses JSON with a first-wins or strict parser while a downstream executor uses `json.loads`, `jq`, or `serde_json::Value` (last-wins), an attacker can smuggle `{"approved": false, "approved": true}` past a policy boundary. Similarly, inspecting a GitHub Actions workflow (`on: [push]`) with PyYAML silently turns key `"on"` into Python `True`, causing `doc.get("on")` to return `None` and skip policy checks on workflow triggers!

#### 3.3 Glob Dialect Divergence Matrix

Basis: documentation (GitHub CODEOWNERS docs, Rust `globset` docs) + execution (`support/probe_hygiene_traps.py`)

TCB path-matching rules (e.g., classifying trusted vs. untrusted paths across a CI validator, a Python gate, a Git rule, and `CODEOWNERS`) fail silently when evaluators assume different glob engines agree. Observed and documented outcomes:

| Test Case (Pattern vs. Path) | Python `fnmatch.fnmatchcase` | Python `PurePosixPath.match` | Python `PurePosixPath.full_match` (3.13+) | `git check-ignore` (`.gitignore`) | Bash Pathname Expansion | GitHub `CODEOWNERS` (doc) | Rust `globset` Default (doc) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`a/*.txt` vs `a/b/c.txt`** (`*` crosses `/`) | **True** | False | False | False | False | False (`*` stops at `/`) | **True** (`literal_separator(false)` default!) |
| **`a/**/*.txt` vs `a/c.txt`** (`**` = 0 dirs) | False | False | **True** | **True** | False default; **True** with `shopt -s globstar` | **True** | **True** |
| **`a/**/*.txt` vs `a/b/d/c.txt`** (`**` = 2 dirs) | **True** | **False** (single-segment `*`!) | **True** | **True** | False default; **True** with `shopt -s globstar` | **True** | **True** |
| **`*.txt` vs `.hidden.txt`** (leading dot) | **True** | **True** | **True** | **True** | **False** default (`True` only with `dotglob`) | **True** | **True** |
| **`a/[!x].txt` vs `a/y.txt`** (`[!x]` negation) | **True** | **True** | **True** | **True** | **True** | **False** (`[...]` treated literally!) | **True** |
| **`a/[^x].txt` vs `a/y.txt`** (`[^x]` negation) | **False** (`^` is literal) | **False** | **False** | **True** | **True** | **False** (`[...]` treated literally!) | **True** |
| **`/root.txt` vs `root.txt`** (leading `/`) | **False** | **False** | **False** | **True** (anchors to repo root) | N/A (filesystem root) | **True** (anchors to repo root) | **False** (literal leading `/`) |
| **`dir/` vs `dir`** (trailing `/`) | **False** | **True** (ignores trailing `/`) | **True** | **False** (matches directories only) | Matches directories only | Matches directories only | Literal `/` |
| **`!pattern` negation & `\#` escape** | Not special | Not special | Not special | Supported | Not special | **Unsupported** (`!` unsupported; leading `#` always comment) | Separate `GlobSet` logic |

**High-risk surprises observed:**
- `PurePosixPath("a/b/d/c.txt").match("a/**/*.txt")` returns **`False`** in Python 3.13! Only `full_match` (Python 3.13+) implements recursive `**` semantics.
- Python's `fnmatch` and Rust `globset`'s default builder both allow single `*` to match `/` (`literal_separator(false)`), diverging from `.gitignore`, `CODEOWNERS`, and POSIX pathname expansion.
- GitHub `CODEOWNERS` silently treats `[a-z]`/`[!x]` as literal characters and ignores `!` negation rules rather than implementing full `.gitignore` syntax.

---

### 4. Bare-Git Tree vs. Working-Tree, `git archive`, and Filesystem TOCTOU Traps

#### 4.1 `.gitattributes` `export-ignore` and `export-subst` Traps in `git archive`

Basis: normative (`gitattributes(5)`, `git-archive(1)`) + execution (`support/probe_hygiene_traps.py`)

By default, `git archive <tree-ish>` evaluates `.gitattributes` files stored **inside the archived tree itself** (as well as `.git/info/attributes` and configured global/system attributes files):
- Any file matching `export-ignore` is **silently omitted** from the resulting archive.
- Any file matching `export-subst` has `$Format:...$` placeholders (e.g., `$Format:%H$`) **silently rewritten** during export.

Empirically on Git `2.56.1`, common attempts to neutralize `.gitattributes` on `git archive` **still fail open**:

| Command | `secret_gate.txt` (`export-ignore` in tree) | `trusted.txt` (`$Format:%H$`, `export-subst` in tree) | Affected by `.git/info/attributes`? |
| :--- | :--- | :--- | :--- |
| `git archive --format=tar HEAD` | **SILENTLY OMITTED** | **REWRITTEN** to commit SHA | **YES** |
| `git -c attr.tree=<empty-tree> archive --format=tar HEAD` | **STILL SILENTLY OMITTED** | **STILL REWRITTEN** | **YES** |
| `git --attr-source=<empty-tree> archive --format=tar HEAD` | **STILL SILENTLY OMITTED** | **STILL REWRITTEN** | **YES** |
| `git archive --worktree-attributes --format=tar HEAD` | Reads **dirty worktree** `.gitattributes` (even worse if untrusted worktree edits it!) | Reads worktree `.gitattributes` | **YES** |
| `git -c attr.tree=<empty-tree> archive --worktree-attributes --format=tar HEAD` | Preserved (unless `.git/info/attributes` sets `export-ignore`!) | Preserved (`hash=$Format:%H$`) | **YES** (empirically still omits `secret_gate.txt` when `.git/info/attributes` marks it `export-ignore`!) |
| **`git ls-tree -r -z HEAD` + `git cat-file --batch`** | **ALWAYS PRESERVED** | **RAW BLOB BYTES** (`hash=$Format:%H$`) | **NO (completely immune)** |

**Why `attr.tree` alone failed on `git archive`:** Without `--worktree-attributes`, `git archive` explicitly reads `.gitattributes` from the archived tree object (`HEAD`), overriding `attr.tree` and `--attr-source`—even in a bare repository. And even with `-c attr.tree=4b825dc642cb6eb9a060e54bf8d69288fbee4904 --worktree-attributes`, `.git/info/attributes` retains highest precedence per `gitattributes(5)`. Bare Git plumbing (`git ls-tree -r -z <commit>` paired with `git cat-file --batch`) reads raw immutable Git objects directly and never consults `.gitattributes`, `.git/info/attributes`, `core.attributesFile`, or clean/smudge filters.

#### 4.2 Symlinks (`mode 120000`) and Gitlinks (`mode 160000`) in Content-Addressed Tree Hashes

Basis: normative (Git object format) + execution (`support/probe_hygiene_traps.py`)

A Git tree object hashes `(mode, name, object_oid)` tuples for its entries:
- For a **symlink (`mode 120000`)**, the referenced blob contains **only the UTF-8/byte link target path string** (e.g., `../outside/payload.txt`), **not** the bytes of the referenced target file. Empirically, when `tcb/policy.txt` is a `120000` symlink pointing to `../outside/payload.txt`, editing `outside/payload.txt` from `BENIGN` to `COMPROMISED` and committing leaves `git rev-parse HEAD:tcb` **bit-for-bit identical** (`4ac6a97db5bd08495317b7fa9dd2e4863de93d5f` before and after), while reading `tcb/policy.txt` from the working tree returns `COMPROMISED`.
- For a **gitlink / submodule (`mode 160000`)**, the tree stores a commit OID rather than a blob or subtree. `git ls-tree -r` emits `160000 commit <oid> <path>` without recursing into the submodule, and `git archive HEAD tcb` silently emits an **empty directory entry** (`type=5`) for the gitlink!

**Hardening invariant (derived):** Any gate that authenticates a TCB subtree by tree hash (`git rev-parse <rev>:<dir>`) or walks a tree with `git ls-tree -r -z` **must** assert that every entry mode is strictly in `{100644, 100755}` (regular non-symlink blobs)—explicitly rejecting `120000` (symlinks) and `160000` (gitlinks)—and reject any non-blob object types.

#### 4.3 Cross-Platform Case/Unicode Collisions and `openat2(2)` TOCTOU Defense

Basis: documentation (`CVE-2021-21300`, `CVE-2024-32002`, `openat2(2)`) + execution (`support/probe_hygiene_traps.py`)

1. **Case and Unicode collisions in a single Git tree:** Git tree objects treat filenames as opaque byte sequences. Empirically, a single Git commit on Linux cleanly stores all four paths `Trusted.lean`, `trusted.lean`, `caf\u00e9.txt` (NFC), and `cafe\u0301.txt` (NFD) simultaneously. On case-insensitive filesystems (default macOS APFS, Windows NTFS) or Unicode-normalizing filesystems (HFS+/APFS), checking out such a tree causes silent overwrites or checkout-order ambiguity—the exact primitive behind RCE vulnerabilities **`CVE-2021-21300`** (Git `2.14.2`–`2.30.0`, case-insensitive symlink + delayed smudge-filter checkout) and **`CVE-2024-32002`** (Git `< 2.45.1` / `< 2.39.4`, case-insensitive `.git`/`.GIT` symlink + recursive submodule clone writing into `.git/hooks/`). TCB tree validators should reject any tree containing two paths that collide under Unicode NFC/NFD normalization or ASCII/Unicode case-folding (`path.casefold()`), as well as any path component matching `.git` (case-insensitively, or NTFS 8.3/trailing-dot variants like `GIT~1`).
2. **Kernel-atomic TOCTOU defense via `openat2(2)`:** User-space `realpath()` followed by `open()` suffers classic check-then-use (TOCTOU) symlink-swap races when another process can mutate the working tree. On Linux `>= 5.6`, `openat2(dirfd, rel_path, &how, sizeof(how))` with `how.resolve = RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS` enforces containment atomically inside the kernel's path-walk loop:
   - `RESOLVE_BENEATH` (`0x08`) forbids escaping `dirfd` via `..` or absolute paths (returns `EXDEV`).
   - `RESOLVE_NO_SYMLINKS` (`0x04`) forbids traversing symlinks in **any** path component—not merely the final component as `O_NOFOLLOW` does—and blocks `/proc/<pid>/fd/*` magic links (returns `ELOOP`).
   - Empirically verified on Linux `7.1.6` (`x86_64`, `SYS_openat2 = 437`): `sub/ok.txt` -> `OK`; `../outside.txt` -> `EXDEV`; `escape_link` -> `ELOOP`; `internal_link/ok.txt` (intermediate symlink) -> `ELOOP`.

## Boundaries

- **Known not to apply:**
  - `openat2(2)` (`RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS`) is Linux-only (`>= 5.6`); it does not exist on macOS or Windows (where portable TCB gates should read directly from bare Git objects via `git ls-tree` + `git cat-file --batch` instead of traversing mutable working trees).
  - `LD_PRELOAD` hijacking of dynamic ELF binaries is suppressed by the kernel (`AT_SECURE=1`) for setuid/setgid or file-capability binaries, though ordinary TCB developer/CI CLIs do not run with `AT_SECURE=1`.
  - `git -c attr.tree=...` does not exist prior to Git `2.43.0`, and as empirically observed on Git `2.56.1`, does not override in-tree `.gitattributes` during `git archive` without `--worktree-attributes`.
- **Not examined:**
  - Actual runtime compilation/execution of a `x86_64-unknown-linux-musl` binary was not executed on this host (no `musl-gcc` or `x86_64-unknown-linux-musl` rustup target was installed); the `PT_INTERP`-absent static ELF `LD_PRELOAD` immunity was empirically verified using `gcc -static` (`glibc 2.43`), and the musl vs. glibc NSS/iconv `dlopen` distinction is grounded in upstream glibc documentation and derived from ELF loader architecture.
  - Direct execution of Rust `tar` / `astral-tokio-tar` / `globset` / `serde_json` binaries was not performed in this probe; their behaviors and CVE/RUSTSEC remediation versions are grounded in upstream advisory records and crate documentation.
  - Windows NTFS-specific path traps (reserved device names `CON`/`NUL`, trailing spaces/dots, ADS `:stream`, 8.3 short names like `GIT~1`) and macOS APFS HFS+ Unicode normalization specifics were not executed on live Windows/macOS kernels.
  - Other shells (`zsh`, `ksh`, `fish`, `busybox ash`) and non-CPython Python runtimes (`PyPy`, `GraalPy`) were not executed.
  - `zip` bomb / overlapping-central-directory / local-header-vs-central-directory differentials beyond duplicate ZIP entry names were not exhaustively probed.
- **Unsupported / stronger conclusions NOT established:**
  - Passing `python3 -I -S -B` does **not** make importing from an untrusted directory containing pre-existing `__pycache__/*.pyc` safe; `-B` never disables reading `.pyc` caches.
  - Passing `tarfile.extractall(..., filter="data")` on Python `3.13.18` does **not** protect against duplicate archive entries, decompression bombs, or case-insensitive collisions on APFS/NTFS.

## Evidence

All empirical probes were executed on `2026-12-10` on Linux `7.1.6` (`x86_64`) using the self-contained runnable script [`support/probe_hygiene_traps.py`](support/probe_hygiene_traps.py) (verified passing under both `python3 -I -B` and `python3 -I -S -B`).

1. **CPython `3.13.18` source & execution:**
   - Source inspection of `/usr/lib/python3.13/importlib/_bootstrap_external.py`: `_classify_pyc` (lines 694–724), `_validate_timestamp_pyc` (lines 727–752), `_validate_hash_pyc` (lines 755–770), and `SourceLoader.get_code` (lines 1105–1170; `sys.dont_write_bytecode` checked only at line 1163 on cache-miss write-back).
   - Source inspection of `/usr/lib/python3.13/tarfile.py`: `_get_filtered_attrs` (lines 798–878), `tar_filter` (lines 883–887), `data_filter` (lines 889–893), and `TarFile.getmember` (lines 2125–2134).
   - Execution via `probe_python_pyc_and_isolation()` in `support/probe_hygiene_traps.py`: verified timestamp-matched `.pyc` (`bitfield=0x0`, 22 bytes) executed `POISONED_TS` under both `python3 -I -B` and `python3 -I -B --check-hash-based-pycs always`; PEP 552 unchecked hash `.pyc` (`bitfield=0x1`) executed `POISONED_PEP552` under `default` and `never` while falling back to source under `always`; `-I` blocked CWD `json.py` shadowing and `PYTHONPATH` but executed a `venv` `site-packages/zzz_probe.pth` hook, while `-I -S` blocked both.
   - Upstream specifications: PEP 552 (`https://peps.python.org/pep-0552/`), PEP 706 (`https://peps.python.org/pep-0706/`), and `CVE-2025-4517` (fixed in Python `3.13.4` / `3.12.11`).
2. **GNU Bash `5.3.9` & GCC `15.2.0` ELF execution:**
   - Execution via `probe_bash_and_elf_traps()` in `support/probe_hygiene_traps.py`: reproduced `if check; then`, `check || ...`, `local x=$(false)` vs `local x; x=$(false)`, `export X=$(false)`, `out=$(false; echo ...)` with/without `shopt -s inherit_errexit`, pipelines with/without `pipefail` and inside `if`, `BASH_ENV` execution (`bash -c` vs `bash --posix -c` and `/bin/sh -c`), `BASH_FUNC_sha256sum%%` command hijacking, and leading-`-` `-v` filename injection inverting `grep needle *` vs `grep needle -- *`.
   - Dynamic vs. static ELF probe: `gcc -O2` produced a binary with `PT_INTERP` (`readelf -l`) hijacked by `LD_PRELOAD`; `gcc -O2 -static` produced a binary with no `PT_INTERP` that printed `REAL_MAIN` under the identical `LD_PRELOAD`.
3. **GNU `tar 1.35`, `jq 1.8.2`, `PyYAML 6.0.3`, `tomllib`, and upstream advisories:**
   - Execution via `probe_archive_and_parser_differentials()` in `support/probe_hygiene_traps.py`: verified duplicate `policy.json` entries across Python `tarfile` (`getmember`, `extractall(filter="data")` -> last-wins) vs GNU `tar` (default last-wins, `--keep-old-files` first-wins + `rc=2`, `-xOf` concatenating both with `rc=0`), `tar_filter` hardlink escape & FIFO creation vs `data_filter` rejection, 1019.8× gzip expansion (10,282 B -> 10,485,760 B), TARmageddon-style ustar `size=0` / PAX `size=1024` parsing in Python `tarfile` and GNU `tar`, JSON duplicate keys (`json.loads`, `jq`, strict `object_pairs_hook`), PyYAML 1.1 coercions (`on` -> `True`, `NO` -> `False`, `1:20` -> `80`, duplicate key last-wins, `<<:` merge), `tomllib` duplicate-key rejection, and 6-way glob divergence across `fnmatch`, `PurePosixPath.match`, `PurePosixPath.full_match`, `git check-ignore`, and Bash.
   - Upstream advisories and specs: `CVE-2025-62518` (`RUSTSEC-2025-0110`, `RUSTSEC-2025-0111`), `CVE-2026-32766` (`RUSTSEC-2026-0066`), `CVE-2026-33055` (`RUSTSEC-2026-0068`), `RUSTSEC-2026-0112`, `RUSTSEC-2026-0145`, RFC 8259 §4, YAML 1.2.2, TOML v1.0.0, POSIX.1-2024 `pax`, GitHub CODEOWNERS documentation, and Rust `globset` / `serde_json` documentation.
4. **Git `2.56.1` & Linux `7.1.6` `openat2(2)` execution:**
   - Execution via `probe_git_tree_and_openat2()` in `support/probe_hygiene_traps.py`: verified `git archive HEAD`, `git -c attr.tree=<empty> archive HEAD`, and `git --attr-source=<empty> archive HEAD` all omitted `export-ignore` and expanded `export-subst`; `.git/info/attributes` overrode even `-c attr.tree=<empty> archive --worktree-attributes`; `git ls-tree -r -z HEAD` + `git cat-file --batch` returned all raw blobs unaltered; `git rev-parse HEAD:tcb` remained unchanged (`4ac6a97db5bd08495317b7fa9dd2e4863de93d5f`) after mutating `outside/payload.txt` behind a `120000` symlink; `git archive` emitted an empty directory for `160000` gitlinks; Git stored `Trusted.lean`, `trusted.lean`, `caf\u00e9.txt`, and `cafe\u0301.txt` simultaneously; and Linux `openat2(RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS)` returned `OK`, `EXDEV`, `ELOOP`, `ELOOP` on the four path cases.
   - Upstream CVEs & man pages: `CVE-2021-21300`, `CVE-2024-32002`, `gitattributes(5)`, `git-archive(1)`, `openat2(2)`.

## Revalidation

To revalidate all empirical findings on a newer Python, Bash, GNU tar, Git, GCC, or Linux kernel release, run the preserved zero-side-effect probe script:

```console
python3 -I -B support/probe_hygiene_traps.py
```

Or without any third-party packages (skipping only the optional PyYAML sub-probe):

```console
python3 -I -S -B support/probe_hygiene_traps.py
```

A passing exit code (`0`) confirms that every asserted trap still reproduces on the host toolchain. If any assertion fails on a newer upstream release:
- Inspect the failing assertion's JSON key to identify which tool changed behavior (for example, if a future CPython adds a flag to disable `.pyc` reads, if `tarfile.data_filter` begins rejecting duplicate member names, or if a future Git changes `git archive` precedence for `attr.tree`).
- For Rust archive/parser advisories (`RUSTSEC-2025-0110`, `RUSTSEC-2026-0066`, `RUSTSEC-2026-0068`, `serde_json`, `globset`), re-check the RustSec Advisory Database (`rustsec/advisory-db`) and target crate release notes rather than inferring continuity from this script.
- For musl static linking, compile a minimal `x86_64-unknown-linux-musl` binary and check `readelf -l <bin>` for absence of `PT_INTERP` and `PT_DYNAMIC` and test under `LD_PRELOAD`.
