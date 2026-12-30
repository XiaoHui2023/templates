#!/usr/bin/env bash
set -euo pipefail

output=$(realpath "$1")
uvm=$(realpath "$2")
probe=$(realpath "$(dirname "${BASH_SOURCE[0]}")/clock_tree_plugins_probe.sv")
build=$(realpath -m "$3")
mkdir -p "$build"
cd "$output"

# The fixture does not instantiate the generic selector or its derivatives.
# Their global associative-array constraints are unsupported by this Verilator version.
mapfile -t files < <(sed -E -e 's/\r$//' -e '\|^node/plugin/(inv_mux|mux|clockmux|mux2|mux4)\.sv$|d' config.f)
if ! "${VERILATOR:-verilator}" --binary --timing --assert -Wno-fatal \
        -j "${JOBS:-4}" --top-module clock_tree_register_probe --timescale 1ns/1ps \
        -DUVM_NO_DPI -I"$uvm" --Mdir "$build/obj" "$uvm/uvm_pkg.sv" \
        fixture_ral.sv "${files[@]}" "$probe" >"$build/build.log" 2>&1; then
    tail -60 "$build/build.log" >&2
    exit 1
fi
"$build/obj/Vclock_tree_register_probe" +UVM_NO_RELNOTES 2>&1 | tee "$build/probe.log"
grep -qF "clock_tree_register_probe PASS:" "$build/probe.log"
if grep -Eq "UVM_(FATAL|ERROR) .+ @|%Fatal|%Error" "$build/probe.log"; then
    exit 1
fi
