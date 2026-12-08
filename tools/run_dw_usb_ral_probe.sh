#!/bin/sh
set -eu

if [ "$#" -ne 3 ]; then
    printf 'Usage: %s GENERATED_DIRECTORY UVM_SOURCE_DIRECTORY LOG_DIRECTORY\n' "$0" >&2
    exit 2
fi

probe=$(cd "$(dirname "$0")" && pwd)/dw_usb_ral_probe.sv
generated=$(cd "$1" && pwd)
uvm=$(cd "$2" && pwd)
mkdir -p "$3"
logs=$(cd "$3" && pwd)
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT

cd "$generated"
"${VERILATOR:-verilator}" --binary --timing --assert -Wno-fatal -j "${JOBS:-4}" \
    --timescale 1ns/1ps --top-module smoke_top --Mdir "$build" -DUVM_NO_DPI \
    "-I$uvm" -MAKEFLAGS 'OPT_FAST=-O0 OPT_SLOW=-O0' \
    "$uvm/uvm_pkg.sv" -f all.f "$probe" >"$logs/compile.log" 2>&1 || {
        tail -80 "$logs/compile.log"
        exit 1
    }

for seed in 137 314; do
    log="$logs/simulation-$seed.log"
    "$build/Vsmoke_top" "+verilator+seed+$seed" "+fixture_seed=$seed" >"$log" 2>&1 || {
        cat "$log"
        exit 1
    }
    grep -q DW_USB_DWC2_HOST_DEVICE_RAL_PASS "$log"
    grep -Eq 'UVM_ERROR[[:space:]]*:[[:space:]]*0' "$log"
    grep -Eq 'UVM_FATAL[[:space:]]*:[[:space:]]*0' "$log"
    grep 'DW_USB_HOST_VECTOR' "$log" >"$logs/vector-$seed.log"
    grep -E 'DW_USB_HOST_VECTOR|seed=|RAL_PASS|UVM_(ERROR|FATAL) ' "$log"
done
for field in 2 3 4; do
    variants=$(awk -v field="$field" '{print $field}' "$logs/vector-137.log" "$logs/vector-314.log" | sort -u | wc -l)
    if [ "$variants" -lt 2 ]; then
        printf 'Host DMA vectors did not vary in field %s.\n' "$field" >&2
        exit 1
    fi
done
