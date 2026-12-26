# QUICKSTART — one complete example in about 15 minutes

**Scope:** one FX5U ladder project on GX Works3 1.130.0.1 + GX Simulator3, Windows x64, Python 3.12+.
Do **not** run this on a machine connected to a real PLC (see the Trust boundary in
[README.md](../README.md#trust-boundary)). The original seed project is never opened: the example copies it.

> **Honesty note (0.3.1):** this walkthrough assembles live-verified primitives (ST program authoring with
> MAIN-scan registration, preview→token→apply, save + cold reopen, owned simulator, device readback, cleanup)
> into one new example. The exact start/stop+timer program in `examples/quickstart_start_stop.py` has **not**
> been re-run live in this docs patch; it is the first task of the pending behaviour benchmark. The timer line
> is a paper example; treat the readback output as expected, not as published evidence.

## 1. Install and check (about 5 minutes)

```powershell
git clone https://github.com/DeLaViaTH/ladderwright-gxworks3.git
cd ladderwright-gxworks3
python -m venv .venv
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 version
powershell -NoProfile -ExecutionPolicy Bypass -File .\gx3ctl.ps1 caps --check
```

`caps --check` must print `"ok":true` in the JSON envelope.

## 2. Make a seed project (about 2 minutes)

```powershell
New-Item -ItemType Directory -Force .\work | Out-Null
$W = ".\gx3ctl.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File $W create .\work\seed.gx3 --cpu FX5U --language ladder --rebuild --save
```

Use a fresh project created by `create` for the first try. You may instead point step 3 at any FX5U project you
own; the script copies it to `examples\work\quickstart_copy.gx3`, so your file is untouched.

## 3. Add the program and drive the simulator (about 5 minutes)

The ST program in [examples/quickstart_start_stop.py](../examples/quickstart_start_stop.py) is:

```text
M100 := (X0 OR M100) AND NOT X1;   (* start X0 seals M100; stop X1 breaks the seal *)
Y0 := M100;                        (* run lamp *)
T1(IN := M100, PT := T#2s);        (* timer on the sealed state *)
Y1 := T1.Q;                        (* Y1 on after 2 s *)
```

Run it through the wrapper so the hidden host is launched at medium integrity:

```powershell
$env:GX3CTL_ENTRY = (Resolve-Path .\examples\quickstart_start_stop.py)
powershell -NoProfile -ExecutionPolicy Bypass -File $W .\work\seed.gx3
```

The script calls the API, which runs the strict gate: validate → backup → import → rebuild → save → cold reopen
in a fresh hidden host → receipt. It fails unless the result is `committed`. Then it starts the owned simulator,
runs the program and writes X0 / X1 while reading back M100, Y0 and Y1. A successful run prints lines close to:

```text
add_st_pou: committed ...\examples\work\run_add_st\receipt.json
after start (expect M100=1 Y0=1): {'M100': 1, 'Y0': 1}
after 2.5 s (expect Y1=1): {'M100': 1, 'Y0': 1, 'Y1': 1}
after stop (expect M100=0 Y0=0): {'M100': 0, 'Y0': 0}
```

The script closes the project, stops the simulator it started and exits. No daemon or lock is left behind.
If you prefer the raw CLI two-step in future runs, `add-st` accepts the same ST body plus
`--var "VAR:T1:TON" --type program --run-dir ... --dry-run`, then the same command with `--token <TOKEN>`.

## 4. What to check, and what is not claimed (about 3 minutes)

| Check | Expected | What it proves |
|---|---|---|
| `add_st_pou` receipt outcome | `committed` | authoring + save + cold reopen passed on your machine |
| M100/Y0 after X0 goes 1 then 0 | both stay 1 | self-hold logic behaves on GX Simulator3 |
| Y1 after 2 s | 1 | timer line works **if** your 1.130 build accepts the TON call; otherwise this is the benchmark gap |
| X1 = 1 | M100, Y0, Y1 = 0 | stop breaks the seal |
| after the run | no `Gxw3Host.exe` / `GXW3.exe` you started remains | cleanup |

The generated `.gx3` and receipts prove tool behaviour, not how *all* agent-written ladder/ST logic behaves —
the 20-task behaviour benchmark is still open (see [STATUS.md](STATUS.md) known gaps). For the current
multi-run workflow, the session daemon (`session open`, `remote run ... --sim`) is documented in
[RECIPES.md](RECIPES.md) §9. For a failure, read [RECOVERY.md](RECOVERY.md) before retrying anything.
