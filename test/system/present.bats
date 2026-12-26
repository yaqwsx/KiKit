#!/usr/bin/env bats

load common

setup() {
    if ! python3 -c "import pcbdraw.html_template"; then
        skip "PcbDraw is not available, skipping"
    fi
    rm -rf web web3d
    echo "This is the page contents!" > boardReadme.md
}

# Usage: presentBoard <output directory> [options]
presentBoard() {
    # KiCAD creates files next to the board, do not pollute the resources
    cp $RES/conn.kicad_pcb presentConn.kicad_pcb
    kikit present boardpage \
        -d boardReadme.md \
        --name "TestBoard" \
        -b conn "Connector" presentConn.kicad_pcb \
        "${@:2}" \
        $1
    [ -s $1/boards/presentConn-front.png ]
    [ -s $1/boards/presentConn-back.png ]
}

@test "Present a page without boards" {
    kikit present boardpage \
        -d boardReadme.md \
        --name "TestBoard" \
        --repository 'https://github.com/yaqwsx/KiKit' \
        web
}

@test "Present a board using both renderers" {
    presentBoard web
    presentBoard web3d --renderer render
    run cmp web/boards/presentConn-front.png web3d/boards/presentConn-front.png
    [ "$status" -eq 1 ]
}
