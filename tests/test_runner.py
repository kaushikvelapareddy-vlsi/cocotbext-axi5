#!/usr/bin/env sh
''':'
exec /usr/bin/env python3w -r .req-cocotb-only.txt "$0" "$@"
'''

# SPDX-License-Identifier: MIT
#
# =============================================================================
# Module: Test runner for the cocotbext-axi5 AXI5 master <-> AXI5 RAM VIP
#
# Description:
# 1. To run (inside an authenticated, bootws'd shell):
#       >   bootws
#       >   setsim questa            # or: setsim vcs
#       >   cd .../cocotbext-axi5/tests
#       >   python3w -r .req-cocotb-only.txt ./test_runner.py -w -s questa
#
#    cocotbext-axi and cocotb are provisioned from .req-cocotb-only.txt; only
#    cocotbext.axi5 (this repo) is added to sys.path below.
#
# 2. Test plan:
#    The DUT is axi5_passthrough.sv - a pure net bundle where the AXI5 master
#    BFM drives the request channels and the AXI5 RAM BFM drives the responses.
#    The same test_module (test_axi5_ram) is exercised across several bus
#    geometries:
#       sim_build_0 -   DATA_WIDTH=64,  ID_WIDTH=8   -> ./sim_build_0/
#       sim_build_1 -   DATA_WIDTH=128, ID_WIDTH=8   -> ./sim_build_1/
#       sim_build_2 -   DATA_WIDTH=32,  ID_WIDTH=4   -> ./sim_build_2/
# =============================================================================

import os, sys, shutil, glob
import argparse
from pathlib import Path

from cocotb.runner import get_runner


# =================================================================================================#
"""Common parameters, paths and files"""
hdl_toplevel_lang = "verilog"
cocotb_test_runner_path = Path(__file__).resolve()
TESTS_DIR = cocotb_test_runner_path.parents[0]
PKG_ROOT = cocotb_test_runner_path.parents[1]                       # cocotbext-axi5/  (cocotbext.axi5)

#   cocotb's runner propagates the runner process's sys.path to the simulator
#   via PYTHONPATH (cocotb.runner._set_env overwrites PYTHONPATH with sys.path),
#   so the package roots must be placed on sys.path here - setting PYTHONPATH in
#   extra_env would be discarded.  cocotbext.axi5 is a PEP 420 namespace
#   package; cocotbext.axi is provided by the installed cocotbext-axi.
for _p in (str(PKG_ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

#   Files needed for this test
sources = [TESTS_DIR / "axi5_passthrough.sv"]

includes = []

#   Questa build/sim args (mirrors the repo's cocotb testbenches)
build_args_questa = [
    "-L", "work",
    "+define+QUESTA",
    "-incr",
    "-suppress", "7061,7033",
    "-svinputport=var",
    "+define+SIMULATION=1",
]

sim_args_questa = [
    # Full VPI read/write access to every design object.  cocotb's Questa
    # runner only injects this for the VHDL/VHPI path, not for a Verilog/SV
    # toplevel over VPI.  Without it, vopt optimizes away the logic-only
    # passthrough DUT's signals and VPI deposits do not persist (signals read
    # back as 'x'), so the BFMs cannot drive/sample the AXI5 channels.
    "-voptargs=-access=rw+/.",
    "-L", "work",
    "-nosyncio",
    "-msgmode", "both",
    "-displaymsgmode", "both",
    "-nowlflock",
    "-suppress", "7063",
]

#   VCS build/sim args
build_args_vcs = [
    "-sverilog",
    "+define+VCS",
    "+define+SIMULATION=1",
]

sim_args_vcs = []


def get_build_args(simulator):
    return build_args_vcs if simulator == "vcs" else build_args_questa


def get_sim_args(simulator):
    return sim_args_vcs if simulator == "vcs" else sim_args_questa


# =================================================================================================#

def get_full_outdir_path(outdir_arg):
    return Path(outdir_arg).resolve() / "run" / "cocotb" / "axi5_vip"


#   returns the command line args
def parse_args():
    parser = argparse.ArgumentParser(description='Cocotb build and sim params')
    parser.add_argument("-s", "--simulator", type=str, default="questa", help="Simulator - 'questa' or 'vcs'")
    parser.add_argument("-o", "--outdir", type=str, default=None, help="out directory")
    parser.add_argument("-w", "--wave", action='store_true', help="Log waves")
    parser.add_argument("-g", "--gui", action='store_true', help="Start sim in gui")
    parser.add_argument("-vb", "--verbose_build", action='store_true', help="Verbose build")
    parser.add_argument("-vs", "--verbose_sim", action='store_true', help="Verbose sim")
    parser.add_argument("-dl", "--cocotb_debug_level", type=str, default="info", help="cocotb log level")
    args = parser.parse_args()
    if args.outdir is None:
        args.outdir = TESTS_DIR
    return args


#   Cache cleanup
def cleanup_cache(build_dir):
    try:
        shutil.rmtree(TESTS_DIR / "__pycache__")
    except Exception:
        pass
    try:
        shutil.rmtree(Path(build_dir) / "work")
    except Exception:
        pass


def make_extra_env(args):
    return {
        "NO_COLOR": "1",
        "COCOTB_LOG_LEVEL": args.cocotb_debug_level.upper(),
    }


def runner_build_and_test(args, hdl_toplevel, test_modules, parameters, extra_env, build_test_dir):
    runner = get_runner(args.simulator)

    runner.build(
        hdl_toplevel=hdl_toplevel,
        hdl_library="work",
        verilog_sources=sources,
        includes=includes,
        build_args=get_build_args(args.simulator),
        parameters=parameters,
        always=True,
        verbose=args.verbose_build,
        build_dir=build_test_dir,
        log_file=Path(build_test_dir) / "build_log.log",
    )

    runner.test(
        hdl_toplevel=hdl_toplevel,
        hdl_toplevel_lang=hdl_toplevel_lang,
        hdl_toplevel_library="work",
        test_module=test_modules,
        test_args=get_sim_args(args.simulator),
        verbose=args.verbose_sim,
        extra_env=extra_env,
        waves=args.wave,
        gui=args.gui,
        build_dir=build_test_dir,
        test_dir=build_test_dir,
    )


HDL_TOPLEVEL = "axi5_passthrough"
TEST_MODULES = ["test_axi5_ram"]


#   DATA_WIDTH=64, ID_WIDTH=8
def run_test_runner_0(args):
    build_test_dir = get_full_outdir_path(args.outdir) / "sim_build_0"
    cleanup_cache(build_test_dir)
    parameters = {"ADDR_WIDTH": "32", "DATA_WIDTH": "64", "ID_WIDTH": "8"}
    runner_build_and_test(args, HDL_TOPLEVEL, TEST_MODULES, parameters, make_extra_env(args), build_test_dir)


#   DATA_WIDTH=128, ID_WIDTH=8
def run_test_runner_1(args):
    build_test_dir = get_full_outdir_path(args.outdir) / "sim_build_1"
    cleanup_cache(build_test_dir)
    parameters = {"ADDR_WIDTH": "32", "DATA_WIDTH": "128", "ID_WIDTH": "8"}
    runner_build_and_test(args, HDL_TOPLEVEL, TEST_MODULES, parameters, make_extra_env(args), build_test_dir)


#   DATA_WIDTH=32, ID_WIDTH=4
def run_test_runner_2(args):
    build_test_dir = get_full_outdir_path(args.outdir) / "sim_build_2"
    cleanup_cache(build_test_dir)
    parameters = {"ADDR_WIDTH": "32", "DATA_WIDTH": "32", "ID_WIDTH": "4"}
    runner_build_and_test(args, HDL_TOPLEVEL, TEST_MODULES, parameters, make_extra_env(args), build_test_dir)


def cleanup_log():
    for pattern in ("./*/*.log", "./*/transcript"):
        for file_path in glob.glob(pattern, recursive=True):
            try:
                os.remove(file_path)
            except OSError:
                pass


if __name__ == "__main__":
    cleanup_log()
    args = parse_args()
    run_test_runner_0(args)
    run_test_runner_1(args)
    run_test_runner_2(args)
