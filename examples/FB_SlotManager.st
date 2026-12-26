(* ============================================================
   FB_SlotManager - Factory I/O Automated Warehouse slot manager
   Target : FX5U / GX Works3 ST
   ------------------------------------------------------------
   ModeStore  = TRUE  : STORE    -> pick a random EMPTY slot
   ModeStore  = FALSE : RETRIEVE -> pick a random FULL slot
   Start      : rising edge starts one selection
   GoHome     : rising edge sends target 55 (home at conveyor)
   ResetSlots : rising edge clears all slot memory (all empty),
                target becomes 0 (no action)
   ------------------------------------------------------------
   D10 / TargetPos : 0 = idle, 1..54 = slot, 55 = home
   Slot memory is kept inside the FB; a slot becomes FULL when
   STORE selects it and EMPTY when RETRIEVE selects it.
   ============================================================ *)
IF NOT Initialized THEN
    Initialized := TRUE;
    Seed := DINT#12345;
    UsedCount := 0;
    EmptyCount := 54;
    TargetPos := 0;
    SlotNo := 0;
    NoSlot := FALSE;
    JobDone := FALSE;
    PrevStart := FALSE;
    PrevGoHome := FALSE;
    PrevReset := FALSE;
    FOR I := 1 TO 54 DO
        Slots[I] := FALSE;
    END_FOR;
END_IF;

(* clear slot table, go idle *)
IF ResetSlots AND NOT PrevReset THEN
    FOR I := 1 TO 54 DO
        Slots[I] := FALSE;
    END_FOR;
    UsedCount := 0;
    EmptyCount := 54;
    SlotNo := 0;
    TargetPos := 0;
    D10 := 0;
    NoSlot := FALSE;
    JobDone := FALSE;
END_IF;
PrevReset := ResetSlots;

(* return to conveyor home *)
IF GoHome AND NOT PrevGoHome THEN
    SlotNo := 0;
    TargetPos := 55;
    D10 := 55;
    NoSlot := FALSE;
    JobDone := FALSE;
END_IF;
PrevGoHome := GoHome;

(* start one slot selection on the rising edge of Start *)
IF Start AND NOT PrevStart THEN
    JobDone := FALSE;
    NoSlot := FALSE;
    (* 16-bit LCG: 0..32767, no overflow in DINT *)
    Seed := (Seed * DINT#25173 + DINT#13849) MOD DINT#32768;

    IF ModeStore THEN
        (* count EMPTY slots *)
        N := 0;
        FOR I := 1 TO 54 DO
            IF NOT Slots[I] THEN
                N := N + 1;
            END_IF;
        END_FOR;

        IF N = 0 THEN
            NoSlot := TRUE;
            SlotNo := 0;
            TargetPos := 55;
            D10 := 55;
        ELSE
            Rand := Seed MOD N;
            K := 0;
            Pick := 0;
            FOR I := 1 TO 54 DO
                IF (NOT Slots[I]) AND (Pick = 0) THEN
                    K := K + 1;
                    IF K = (Rand + 1) THEN
                        Pick := I;
                    END_IF;
                END_IF;
            END_FOR;
            IF Pick > 0 THEN
                Slots[Pick] := TRUE;
                SlotNo := Pick;
                TargetPos := Pick;
                D10 := Pick;
                JobDone := TRUE;
            END_IF;
        END_IF;
    ELSE
        (* count FULL slots *)
        N := 0;
        FOR I := 1 TO 54 DO
            IF Slots[I] THEN
                N := N + 1;
            END_IF;
        END_FOR;

        IF N = 0 THEN
            NoSlot := TRUE;
            SlotNo := 0;
            TargetPos := 55;
            D10 := 55;
        ELSE
            Rand := Seed MOD N;
            K := 0;
            Pick := 0;
            FOR I := 1 TO 54 DO
                IF Slots[I] AND (Pick = 0) THEN
                    K := K + 1;
                    IF K = (Rand + 1) THEN
                        Pick := I;
                    END_IF;
                END_IF;
            END_FOR;
            IF Pick > 0 THEN
                Slots[Pick] := FALSE;
                SlotNo := Pick;
                TargetPos := Pick;
                D10 := Pick;
                JobDone := TRUE;
            END_IF;
        END_IF;
    END_IF;

    (* refresh counters *)
    N := 0;
    FOR I := 1 TO 54 DO
        IF Slots[I] THEN
            N := N + 1;
        END_IF;
    END_FOR;
    UsedCount := N;
    EmptyCount := 54 - N;
END_IF;
PrevStart := Start;
