"""Interpret the FX5U simulator PLC state devices (U-14 convenience helper).

Pure functions only: no host, no GUI.  ``Project.plc_state()`` reads the
devices with ``read_devices`` and passes the raw values here.

Verified live on GX Works3 1.130.0.1 / OpenIF 35 / FX5U / GX Simulator3
(``docs/experiments/E5.md``, ``docs/SIMULATOR.md``):

* ``SD203`` -- CPU action state: ``0`` RUN, ``2`` STOP (the FX5 manual lists
  ``3`` = PAUSE; that value is documented but was not exercised live in E5).
* ``SM403`` -- RUN monitor: ``1`` RUN, ``0`` STOP.  The first scan right after
  ``sim_start``/RUN may still read ``0``, so ``run`` requires both devices to
  agree (``run``/``stop`` are False and ``consistent`` is False during that
  window).
* ``SD0`` -- latest error code: ``0`` = no diagnostic error (E5 read ``0`` in
  both RUN and STOP).

``GetPlcRunStatus`` is unavailable on the FX5U simulator (``0x2C039001``), so
the state comes from ``read_devices(["SD203", "SM403", "SD0"])``.
"""
from __future__ import annotations

#: Devices read (in this order) by ``Project.plc_state()``.
STATE_DEVICES = ("SD203", "SM403", "SD0")

# SD203 CPU action state values (FX5 manual; 0/2 live-verified in E5).
SD203_STATES = {0: "run", 2: "stop", 3: "pause"}

RUN_SD203 = 0
STOP_SD203 = 2
PAUSE_SD203 = 3
RUN_SM403 = 1
STOP_SM403 = 0


def classify_plc_state(sd203, sm403, sd0=0):
    """Map raw ``SD203``/``SM403``/``SD0`` values to a structured state dict.

    Returns ``{"sd203", "sm403", "sd0", "mode", "run", "stop", "pause",
    "consistent", "error"}``:

    * ``mode`` follows ``SD203`` alone (``"run"``/``"stop"``/``"pause"``/
      ``"unknown"``).
    * ``run`` is True only when ``SD203 == 0`` and ``SM403 == 1``; ``stop`` is
      True only when ``SD203 == 2`` and ``SM403 == 0``.  A transient mismatch
      (e.g. the first scan after start, ``SM403 == 0`` with ``SD203 == 0``)
      yields ``run == stop == False`` and ``consistent == False``.
    * ``pause`` is ``SD203 == 3`` (documented, not live-verified).
    * ``error`` is True when the latest error code ``SD0`` is non-zero.
    """
    sd203 = int(sd203)
    sm403 = int(sm403)
    sd0 = int(sd0)
    mode = SD203_STATES.get(sd203, "unknown")
    run = sd203 == RUN_SD203 and sm403 == RUN_SM403
    stop = sd203 == STOP_SD203 and sm403 == STOP_SM403
    return {
        "sd203": sd203,
        "sm403": sm403,
        "sd0": sd0,
        "mode": mode,
        "run": run,
        "stop": stop,
        "pause": sd203 == PAUSE_SD203,
        "consistent": run or stop,
        "error": bool(sd0),
    }
