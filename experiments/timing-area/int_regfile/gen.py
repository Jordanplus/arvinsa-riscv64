"""int_regfile: the physical register file, of flip-flops, NumRead x NumWrite ports."""
# The ports and parameters are in brief.json.
LOCAL = {"ADDR_WIDTH": "$clog2(Depth)"}

BODY = """
logic [NumRead-1:0][ADDR_WIDTH-1:0]  raddr_q;  // stage 1: the inputs
logic [NumWrite-1:0][ADDR_WIDTH-1:0] waddr_q;
logic [NumWrite-1:0][Width-1:0]      wdata_q;
logic [NumWrite-1:0]                 wen_q;
logic [NumRead-1:0][Depth-1:0]       rsel;     // one bit for each register
logic [NumWrite-1:0][Depth-1:0]      wsel;
logic [Depth-1:0]                    we;       // register is written
logic [NumRead-1:0][Width-1:0]       rdata_d;
logic [NumRead-1:0][Width-1:0]       rdata_q;  // stage 2: the values

for (genvar r = 0; r < NumRead; r++) begin : gen_rdec
  int_regfile_dec #(.Depth(Depth)) u_dec (.en_i(1'b1), .addr_i(raddr_q[r]), .sel_o(rsel[r]));
end
for (genvar w = 0; w < NumWrite; w++) begin : gen_wdec
  int_regfile_dec #(.Depth(Depth)) u_dec (.en_i(wen_q[w]), .addr_i(waddr_q[w]), .sel_o(wsel[w]));
end

always_comb begin
  we = '0;
  for (int w = 0; w < NumWrite; w++) begin
    we |= wsel[w];
  end
end

for (genvar b = 0; b < Width; b++) begin : gen_col
  logic [NumWrite-1:0] wd;
  logic [NumRead-1:0]  rd;
  for (genvar w = 0; w < NumWrite; w++) begin : gen_wd
    assign wd[w] = wdata_q[w][b];
  end
  for (genvar r = 0; r < NumRead; r++) begin : gen_rd
    assign rdata_d[r][b] = rd[r];
  end
  int_regfile_col #(.NumRead(NumRead), .NumWrite(NumWrite), .Depth(Depth)) u_col (
    .clk_i(clk_i), .we_i(we), .wsel_i(wsel), .wd_i(wd), .rsel_i(rsel), .rd_o(rd));
end

always_ff @(posedge clk_i or negedge rst_n_i) begin
  if (!rst_n_i) begin
    wen_q <= '0;
  end else begin
    wen_q <= wen_i;
  end
end

always_ff @(posedge clk_i) begin
  raddr_q <= raddr_i;
  waddr_q <= waddr_i;
  wdata_q <= wdata_i;
  rdata_q <= rdata_d;
end

assign rdata_o = rdata_q;
"""

# Synthesis optimizes each module on its own. As one piece it mixes the decoders with the columns, and the wires get four times as long.
SUB = {
    "int_regfile_dec": ("decoder of one port", {"Depth": 128}, {"ADDR_WIDTH": "$clog2(Depth)"}, [
        ("en_i", "in", 1, "port is used"), ("addr_i", "in", "ADDR_WIDTH", "register"), ("sel_o", "out", "Depth", "one bit for each register")], """
always_comb begin
  for (int e = 0; e < Depth; e++) begin
    sel_o[e] = en_i && (addr_i == ADDR_WIDTH'(e));
  end
end
"""),
    "int_regfile_col": ("one bit of all registers", {"NumRead": 8, "NumWrite": 4, "Depth": 128}, {}, [
        ("clk_i", "in", 1, "clock"), ("we_i", "in", "Depth", "register is written"), ("wsel_i", "in", "NumWrite*Depth", "by this port"),
        ("wd_i", "in", "NumWrite", "new value"), ("rsel_i", "in", "NumRead*Depth", "register that each read port wants"), ("rd_o", "out", "NumRead", "value")], """
logic [Depth-1:0] regs_q;
logic [Depth-1:0] wval;

always_comb begin
  wval = '0;
  rd_o = '0;
  for (int e = 0; e < Depth; e++) begin
    for (int w = 0; w < NumWrite; w++) begin
      wval[e] |= wsel_i[w*Depth+e] & wd_i[w];
    end
    for (int r = 0; r < NumRead; r++) begin
      rd_o[r] |= rsel_i[r*Depth+e] & regs_q[e];
    end
  end
end

always_ff @(posedge clk_i) begin
  for (int e = 0; e < Depth; e++) begin
    if (we_i[e]) begin
      regs_q[e] <= wval[e];
    end
  end
end
""")}
