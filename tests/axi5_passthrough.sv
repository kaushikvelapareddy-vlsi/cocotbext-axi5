// SPDX-License-Identifier: MIT
//
// AXI5 passthrough "DUT" for the cocotbext-axi5 master <-> RAM cosimulation.
//
// The cocotbext-axi5 master drives the request channels (AW/W/AR) and samples
// the response channels (B/R); the cocotbext-axi5 RAM does the reverse.  No RTL
// logic is required - the two BFMs meet on these shared signals.
//
// IMPORTANT (Questa/VCS): the signals are declared as module-internal `logic`
// *variables*, NOT as `wire` ports.  A cocotb/VPI deposit onto a net (`wire`)
// is not retained in Questa - the net is continuously re-resolved from its HDL
// drivers (here, none), so a write-once value such as `awid` reverts to 'x'
// before the slave samples it.  Deposits onto variables persist, so the BFMs
// can drive and hold every signal reliably.  clk/rst are also variables (the
// cocotb Clock and reset coroutine drive them).

`timescale 1ns / 1ps

module axi5_passthrough #(
    parameter ADDR_WIDTH = 32,
    parameter DATA_WIDTH = 64,
    parameter ID_WIDTH   = 8,
    parameter STRB_WIDTH = DATA_WIDTH/8,
    parameter POISON_WIDTH = DATA_WIDTH/64 < 1 ? 1 : DATA_WIDTH/64,
    parameter TAG_WIDTH  = (DATA_WIDTH/8/16 < 1 ? 1 : DATA_WIDTH/8/16) * 4
) ();

    // Clock and reset (driven by cocotb)
    logic                    clk;
    logic                    rst;

    // Write address channel
    logic [ID_WIDTH-1:0]     axi_awid;
    logic [ADDR_WIDTH-1:0]   axi_awaddr;
    logic [7:0]              axi_awlen;
    logic [2:0]              axi_awsize;
    logic [1:0]              axi_awburst;
    logic [5:0]              axi_awatop;
    logic [1:0]              axi_awtagop;
    logic                    axi_awakeup;
    logic                    axi_awtrace;
    logic                    axi_awvalid;
    logic                    axi_awready;

    // Write data channel
    logic [DATA_WIDTH-1:0]   axi_wdata;
    logic [STRB_WIDTH-1:0]   axi_wstrb;
    logic [POISON_WIDTH-1:0] axi_wpoison;
    logic [TAG_WIDTH-1:0]    axi_wtag;
    logic                    axi_wlast;
    logic                    axi_wvalid;
    logic                    axi_wready;

    // Write response channel
    logic [ID_WIDTH-1:0]     axi_bid;
    logic [1:0]              axi_bresp;
    logic                    axi_btagmatch;
    logic                    axi_bvalid;
    logic                    axi_bready;

    // Read address channel
    logic [ID_WIDTH-1:0]     axi_arid;
    logic [ADDR_WIDTH-1:0]   axi_araddr;
    logic [7:0]              axi_arlen;
    logic [2:0]              axi_arsize;
    logic [1:0]              axi_arburst;
    logic [1:0]              axi_artagop;
    logic                    axi_arwakeup;
    logic                    axi_artrace;
    logic                    axi_arvalid;
    logic                    axi_arready;

    // Read data channel
    logic [ID_WIDTH-1:0]     axi_rid;
    logic [DATA_WIDTH-1:0]   axi_rdata;
    logic [1:0]              axi_rresp;
    logic [POISON_WIDTH-1:0] axi_rpoison;
    logic [TAG_WIDTH-1:0]    axi_rtag;
    logic                    axi_rtagmatch;
    logic                    axi_rlast;
    logic                    axi_rvalid;
    logic                    axi_rready;

    // Pure variable bundle: every signal is driven by one of the two BFMs.

endmodule
