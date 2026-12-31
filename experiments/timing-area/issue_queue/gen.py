"""issue_queue: wakeup and select in one cycle, oldest first for each issue port."""
# The ports and parameters are in brief.json.
LOCAL = {"BANK": "Entries / Width", "IDX_WIDTH": "$clog2(Entries)", "NUM_WAKE": "Width + NumExt", "NUM_PAIR": "Entries * (Entries - 1) / 2"}

BODY = """
logic [Width-1:0]                       in_valid_q;  // stage 1: the inputs
logic [Width-1:0][1:0][TagWidth-1:0]    in_src_q;
logic [Width-1:0][1:0]                  in_rdy_q;
logic [Width-1:0][TagWidth-1:0]         in_dst_q;
logic [Width-1:0][Width-1:0]            in_port_q;
logic [NUM_WAKE-1:0]                    wake_valid_q;  // registers that are there from this cycle on
logic [NUM_WAKE-1:0][TagWidth-1:0]      wake_tag_q;

logic [Entries-1:0]                     valid_q;     // the entries
logic [Entries-1:0][1:0][TagWidth-1:0]  src_q;
logic [Entries-1:0][1:0]                rdy_q;
logic [Entries-1:0][TagWidth-1:0]       dst_q;
logic [Entries-1:0][Width-1:0]          port_q;
logic [NUM_PAIR-1:0]                    older_q;     // bit e*(e-1)/2+j, for j < e: j is older than e
logic [Entries-1:0][Entries-1:0]        older;       // older[e][j]: j is older than e
logic [Width-1:0][BANK-1:0]             bank_free;

logic [Entries-1:0]                     alloc;       // entry gets the instruction of its lane
logic [Entries-1:0][1:0]                rdy;         // ready bits with the wakeups of this cycle
logic [Width-1:0][1:0]                  in_rdy;
logic [Entries-1:0][1:0]                hit;         // a wakeup of this cycle has the tag
logic [Width-1:0][1:0]                  in_hit;
logic [Entries-1:0][Width-1:0]          blocked;     // an older one is ready for the port
logic [Width-1:0][Entries-1:0]          req;
logic [Width-1:0][Entries-1:0]          grant;
logic [Entries-1:0]                     issued;
logic [Entries-1:0]                     taken;       // entry is in use after this cycle, if nothing issues
logic [Entries-1:0]                     valid_d;
logic [Width-1:0]                       out_valid_d;
logic [Width-1:0][TagWidth-1:0]         out_dst_d;
logic [Width-1:0][IDX_WIDTH-1:0]         out_idx_d;
logic [Width-1:0][IDX_WIDTH-1:0]         out_idx_q;
logic [Width-1:0]                       in_ready_d;
logic [Width-1:0]                       in_ready_q;

// Entry e belongs to lane e % Width. The first free one of the bank is taken.
always_comb begin
  alloc = '0;
  for (int l = 0; l < Width; l++) begin
    for (int b = BANK - 1; b >= 0; b--) begin
      if (!valid_q[b*Width+l]) begin
        for (int c = 0; c < BANK; c++) begin
          alloc[c*Width+l] = in_valid_q[l] && (c == b);
        end
      end
    end
  end
end

for (genvar s = 0; s < 2; s++) begin : gen_src
  for (genvar e = 0; e < Entries; e++) begin : gen_entry
    issue_queue_cam #(.NumWake(NUM_WAKE), .TagWidth(TagWidth)) u_cam (
      .tag_i(src_q[e][s]), .valid_i(wake_valid_q), .wake_i(wake_tag_q), .hit_o(hit[e][s]));
  end
  for (genvar l = 0; l < Width; l++) begin : gen_lane
    issue_queue_cam #(.NumWake(NUM_WAKE), .TagWidth(TagWidth)) u_cam (
      .tag_i(in_src_q[l][s]), .valid_i(wake_valid_q), .wake_i(wake_tag_q), .hit_o(in_hit[l][s]));
  end
end

assign rdy    = rdy_q | hit;
assign in_rdy = in_rdy_q | in_hit;

always_comb begin
  older = '0;
  for (int e = 1; e < Entries; e++) begin
    for (int j = 0; j < e; j++) begin
      older[e][j] = older_q[e*(e-1)/2+j];
      older[j][e] = !older_q[e*(e-1)/2+j];
    end
  end
end

for (genvar e = 0; e < Entries; e++) begin : gen_row
  issue_queue_row #(.Entries(Entries), .Width(Width)) u_row (.older_i(older[e]), .req_i(req), .blocked_o(blocked[e]));
end
for (genvar p = 0; p < Width; p++) begin : gen_mux
  issue_queue_mux #(.Entries(Entries), .TagWidth(TagWidth)) u_mux (
    .grant_i(grant[p]), .dst_i(dst_q), .dst_o(out_dst_d[p]), .idx_o(out_idx_d[p]));
end

always_comb begin
  for (int p = 0; p < Width; p++) begin
    for (int e = 0; e < Entries; e++) begin
      req[p][e] = valid_q[e] && port_q[e][p] && (&rdy[e]);
    end
    out_valid_d[p] = |req[p];
  end
end

always_comb begin
  issued = '0;
  for (int p = 0; p < Width; p++) begin
    for (int e = 0; e < Entries; e++) begin
      grant[p][e] = req[p][e] && !blocked[e][p];
      issued[e]  |= grant[p][e];
    end
  end
end

// A lane may send if two entries of its bank are free after this cycle: one is for what it sends right now. What issues now
// does not count yet, and what enters now takes one more.
always_comb begin
  taken      = valid_q | alloc;
  valid_d    = taken & ~issued;
  for (int l = 0; l < Width; l++) begin
    for (int b = 0; b < BANK; b++) begin
      bank_free[l][b] = !valid_q[b*Width+l];
    end
    in_ready_d[l] = $countones(bank_free[l]) >= (in_valid_q[l] ? 3 : 2);
  end
end

always_ff @(posedge clk_i or negedge rst_n_i) begin
  if (!rst_n_i) begin
    in_valid_q   <= '0;
    wake_valid_q <= '0;
    valid_q      <= '0;
    in_ready_q   <= '0;
  end else begin
    in_valid_q   <= in_valid_i & in_ready_q;
    wake_valid_q <= {ext_valid_i, out_valid_d};
    valid_q      <= valid_d;
    in_ready_q   <= in_ready_d;
  end
end

always_ff @(posedge clk_i) begin
  in_src_q   <= in_src_i;
  in_rdy_q   <= in_src_ready_i;
  in_dst_q   <= in_dst_i;
  in_port_q  <= in_port_i;
  wake_tag_q <= {ext_tag_i, out_dst_d};
  out_idx_q  <= out_idx_d;
  for (int e = 0; e < Entries; e++) begin
    rdy_q[e] <= rdy[e];
    if (alloc[e]) begin
      src_q[e]   <= in_src_q[e%Width];
      rdy_q[e]   <= in_rdy[e%Width];
      dst_q[e]   <= in_dst_q[e%Width];
      port_q[e]  <= in_port_q[e%Width];
    end
    for (int j = 0; j < e; j++) begin
      if (alloc[e]) begin
        older_q[e*(e-1)/2+j] <= valid_q[j] || (alloc[j] && (j % Width < e % Width));
      end else if (alloc[j]) begin
        older_q[e*(e-1)/2+j] <= 1'b0;
      end
    end
  end
end

assign in_ready_o  = in_ready_q;
assign out_valid_o = wake_valid_q[Width-1:0];
assign out_dst_o   = wake_tag_q[Width-1:0];
assign out_idx_o   = out_idx_q;
"""

# Synthesis optimizes each module on its own. As one piece it mixes the entries, and the wires get longer.
SUB = {
    "issue_queue_cam": ("compares one source with all wakeups", {"NumWake": 6, "TagWidth": 8}, {}, [
        ("tag_i", "in", "TagWidth", "source"), ("valid_i", "in", "NumWake", "wakeup is there"), ("wake_i", "in", "NumWake*TagWidth", "its register"),
        ("hit_o", "out", 1, "one of them has the tag")], """
always_comb begin
  hit_o = 1'b0;
  for (int w = 0; w < NumWake; w++) begin
    hit_o |= valid_i[w] && (wake_i[w*TagWidth+:TagWidth] == tag_i);
  end
end
"""),
    "issue_queue_row": ("the age row of one entry", {"Entries": 48, "Width": 4}, {}, [
        ("older_i", "in", "Entries", "entries that are older than this one"), ("req_i", "in", "Width*Entries", "entries that are ready, for each port"),
        ("blocked_o", "out", "Width", "an older one is ready for the port")], """
always_comb begin
  for (int p = 0; p < Width; p++) begin
    blocked_o[p] = |(req_i[p*Entries+:Entries] & older_i);
  end
end
"""),
    "issue_queue_mux": ("what one port issues", {"Entries": 48, "TagWidth": 8}, {"IDX_WIDTH": "$clog2(Entries)"}, [
        ("grant_i", "in", "Entries", "at most one bit"), ("dst_i", "in", "Entries*TagWidth", "result registers"), ("dst_o", "out", "TagWidth", "the one of the entry"),
        ("idx_o", "out", "IDX_WIDTH", "number of the entry")], """
always_comb begin
  dst_o = '0;
  idx_o = '0;
  for (int e = 0; e < Entries; e++) begin
    dst_o |= dst_i[e*TagWidth+:TagWidth] & {TagWidth{grant_i[e]}};
    idx_o |= IDX_WIDTH'(e) & {IDX_WIDTH{grant_i[e]}};
  end
end
""")}
