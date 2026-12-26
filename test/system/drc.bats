#!/usr/bin/env bats

load common

@test "Basic DRC" {
    echo "KiCAD version: $(kikit-info kicadversion)"

    if [ $(kikit-info drcapi) -lt 1 ]; then
        skip "KiCAD $(kikit-info kicadversion) does not support DRC API"
    fi

    run kikit drc run $RES/conn.kicad_pcb
    echo "Report of success\n: $output"
    [ "$status" -eq 0 ]

    run kikit drc run $RES/conn-fail.kicad_pcb
    echo "Report of fail\n: $output"
    [ "$status" -eq 1 ]

    SUFFIX=""
    if [ $(kikit-info kicadversion) = "8.0"  ]; then
        SUFFIX="-v8"
    fi
    if [ $(kikit-info kicadversion) = "9.0"  ]; then
        SUFFIX="-v9"
    fi

    run kikit drc run $RES/conn-fail-ignored${SUFFIX}.kicad_pcb
    echo "Report of fail-ignored\n: $output"
    [ "$status" -eq 0 ]
}

# Copy a board, remove its tracks and report the missing connections as warnings
unroute() {
    python3 - "$1" "$2" <<EOF
import json, sys
import pcbnew

source, target = sys.argv[1:]
board = pcbnew.LoadBoard(source + ".kicad_pcb")
for track in list(board.GetTracks()):
    board.Delete(track)
board.Save(target + ".kicad_pcb")

with open(source + ".kicad_pro", encoding="utf-8") as f:
    project = json.load(f)
severities = project["board"]["design_settings"]["rule_severities"]
severities["unconnected_items"] = "warning"
with open(target + ".kicad_pro", "w", encoding="utf-8") as f:
    json.dump(project, f)
EOF
}

@test "DRC errors are not hidden by unconnected items warnings" {
    unroute $RES/conn-fail unrouted-fail
    run kikit drc run unrouted-fail.kicad_pcb
    echo "Report of errors and warnings\n: $output"
    [ "$status" -eq 1 ]

    run kikit fab oshpark unrouted-fail.kicad_pcb unrouted-fail-fab
    echo "Fab output\n: $output"
    [ "$status" -eq 1 ]
    [ ! -e unrouted-fail-fab/gerbers.zip ]

    unroute $RES/conn unrouted
    run kikit drc run unrouted.kicad_pcb
    echo "Report of warnings\n: $output"
    [ "$status" -eq 0 ]

    run kikit drc run --level warning unrouted.kicad_pcb
    echo "Report of warnings on the warning level\n: $output"
    [ "$status" -eq 1 ]
}

@test "DRC reports problems without a traceback" {
    run kikit drc run missing.kicad_pcb
    echo "Report of a missing board\n: $output"
    [ "$status" -eq 1 ]
    [[ "$output" == *"An error occurred: "*"missing.kicad_pcb"* ]]
    [[ "$output" != *"Traceback"* ]]
}

@test "DRC tests schematic parity on request" {
    PROJECT=assembly_project_1_KiCAD7
    cp -r $RES/$PROJECT parity
    # Remove a footprint from the board; by default, it is reported as a warning
    python3 - parity/$PROJECT <<EOF
import sys
import pcbnew

board = pcbnew.LoadBoard(sys.argv[1] + ".kicad_pcb")
board.Delete(list(board.GetFootprints())[0])
board.Save(sys.argv[1] + ".kicad_pcb")
EOF

    run kikit drc run --level warning parity/$PROJECT.kicad_pcb
    echo "Report without parity\n: $output"
    [[ "$output" != *"[missing_footprint]"* ]]

    run kikit drc run --level warning --schematicParity parity/$PROJECT.kicad_pcb
    echo "Report with parity\n: $output"
    [ "$status" -eq 1 ]
    [[ "$output" == *"schematic parity issues"* ]]
    [[ "$output" == *"[missing_footprint]"* ]]

    rm parity/$PROJECT.kicad_sch
    run kikit drc run --schematicParity parity/$PROJECT.kicad_pcb
    echo "Report without the schematic\n: $output"
    [ "$status" -eq 1 ]
    [[ "$output" == *"An error occurred: Cannot test schematic parity"* ]]
}
