"""load_store_queue: data from older stores for loads, and loads that ran before an older store."""
# The ports and parameters are in brief.json.
LOCAL = {"LQ_IDX": "$clog2(LqEntries)", "SQ_IDX": "$clog2(SqEntries)"}

BODY = """
logic [NumLoad-1:0]                 ld_valid_q;  // stage 1: the inputs
logic [NumLoad-1:0][AddrWidth-1:0]  ld_addr_q;
logic [NumLoad-1:0][7:0]            ld_mask_q;
logic [NumLoad-1:0][LQ_IDX-1:0]      ld_idx_q;
logic [NumLoad-1:0][SQ_IDX:0]        ld_sq_head_q;
logic [NumLoad-1:0][SQ_IDX:0]        ld_sq_tail_q;
logic [NumStore-1:0]                st_valid_q;
logic [NumStore-1:0][AddrWidth-1:0] st_addr_q;
logic [NumStore-1:0][7:0]           st_mask_q;
logic [NumStore-1:0][63:0]          st_data_q;
logic [NumStore-1:0][SQ_IDX-1:0]     st_idx_q;
logic [NumStore-1:0][LQ_IDX:0]       st_lq_head_q;
logic [NumStore-1:0][LQ_IDX:0]       st_lq_tail_q;

logic [SqEntries-1:0]                sq_valid_q;  // store has its address and data
logic [SqEntries-1:0][AddrWidth-1:0] sq_addr_q;
logic [SqEntries-1:0][7:0]           sq_mask_q;
logic [SqEntries-1:0][63:0]          sq_data_q;
logic [LqEntries-1:0]                lq_valid_q;  // load has run
logic [LqEntries-1:0][AddrWidth-1:0] lq_addr_q;
logic [LqEntries-1:0][7:0]           lq_mask_q;

logic [NumLoad-1:0][SqEntries-1:0]  sq_below_head;  // thermometer codes of the pointers
logic [NumLoad-1:0][SqEntries-1:0]  sq_below_tail;
logic [NumLoad-1:0][SqEntries-1:0]  sq_older;       // store is older than the load
logic [NumLoad-1:0][SqEntries-1:0]  sq_hit;         // and has a byte of it
logic [NumLoad-1:0][SqEntries-1:0]  sq_low;         // the hits of this lap
logic [NumLoad-1:0][SqEntries-1:0]  sq_low_above;   // there is one of them above this entry
logic [NumLoad-1:0][SqEntries-1:0]  sq_all_above;   // the same for all hits
logic [NumLoad-1:0][SqEntries-1:0]  sq_sel_d;       // the youngest hit
logic [NumLoad-1:0][SqEntries-1:0]  sq_sel_q;
logic [NumLoad-1:0]                 unknown_d;
logic [NumLoad-1:0]                 unknown_q;
logic [NumLoad-1:0][7:0]            mask_q;         // stage 2
logic [NumLoad-1:0]                 full;
logic [NumLoad-1:0][63:0]           fwd_data_d;
logic [NumLoad-1:0][63:0]           fwd_data_q;
logic [NumLoad-1:0]                 fwd_hit_q;
logic [NumLoad-1:0]                 fwd_wait_q;
logic [NumLoad-1:0]                 fwd_unknown_q;

logic [NumStore-1:0][LqEntries-1:0] lq_below_head;
logic [NumStore-1:0][LqEntries-1:0] lq_below_tail;
logic [NumStore-1:0][LqEntries-1:0] lq_younger;
logic [NumStore-1:0][LqEntries-1:0] lq_hit;
logic [NumStore-1:0][LqEntries-1:0] lq_high;
logic [NumStore-1:0][LqEntries-1:0] lq_high_below;
logic [NumStore-1:0][LqEntries-1:0] lq_all_below;
logic [NumStore-1:0][LqEntries-1:0] lq_sel;
logic [NumStore-1:0][LQ_IDX-1:0]     viol_idx_d;
logic [NumStore-1:0][LQ_IDX-1:0]     viol_idx_q;
logic [NumStore-1:0]                viol_valid_q;

// Older stores are from head to tail; with another lap in the pointers, those are the ones outside of tail to head.
// The youngest is the highest below tail, or, if there is none, the highest of all. Both are found at the same time, each with
// $clog2 stages of OR: written as one search after the other, synthesis makes a chain through all entries of it.
always_comb begin
  for (int l = 0; l < NumLoad; l++) begin
    for (int e = 0; e < SqEntries; e++) begin
      sq_below_head[l][e] = SQ_IDX'(e) < ld_sq_head_q[l][SQ_IDX-1:0];
      sq_below_tail[l][e] = SQ_IDX'(e) < ld_sq_tail_q[l][SQ_IDX-1:0];
    end
    sq_older[l] = (ld_sq_head_q[l][SQ_IDX] == ld_sq_tail_q[l][SQ_IDX]) ? (sq_below_tail[l] & ~sq_below_head[l])
                                                                     : (sq_below_tail[l] | ~sq_below_head[l]);
    for (int e = 0; e < SqEntries; e++) begin
      sq_hit[l][e] = ld_valid_q[l] && sq_older[l][e] && sq_valid_q[e] && (sq_addr_q[e] == ld_addr_q[l]) && (|(sq_mask_q[e] & ld_mask_q[l]));
    end
    sq_low[l]       = sq_hit[l] & sq_below_tail[l];
    sq_low_above[l] = sq_low[l] >> 1;
    sq_all_above[l] = sq_hit[l] >> 1;
    for (int k = 0; k < SQ_IDX; k++) begin
      sq_low_above[l] |= sq_low_above[l] >> (1 << k);
      sq_all_above[l] |= sq_all_above[l] >> (1 << k);
    end
    unknown_d[l] = ld_valid_q[l] && (|(sq_older[l] & ~sq_valid_q));
    sq_sel_d[l]  = (|sq_low[l]) ? (sq_low[l] & ~sq_low_above[l]) : (sq_hit[l] & ~sq_all_above[l]);
  end
end

always_comb begin
  fwd_data_d = '0;
  full       = '0;
  for (int l = 0; l < NumLoad; l++) begin
    for (int e = 0; e < SqEntries; e++) begin
      fwd_data_d[l] |= sq_data_q[e] & {64{sq_sel_q[l][e]}};
      full[l]       |= sq_sel_q[l][e] && ((mask_q[l] & ~sq_mask_q[e]) == 8'd0);
    end
  end
end

// Younger loads are from head to tail. The oldest is the lowest from head on, or, if there is none, the lowest of all.
always_comb begin
  viol_idx_d = '0;
  for (int s = 0; s < NumStore; s++) begin
    for (int e = 0; e < LqEntries; e++) begin
      lq_below_head[s][e] = LQ_IDX'(e) < st_lq_head_q[s][LQ_IDX-1:0];
      lq_below_tail[s][e] = LQ_IDX'(e) < st_lq_tail_q[s][LQ_IDX-1:0];
    end
    lq_younger[s] = (st_lq_head_q[s][LQ_IDX] == st_lq_tail_q[s][LQ_IDX]) ? (lq_below_tail[s] & ~lq_below_head[s])
                                                                       : (lq_below_tail[s] | ~lq_below_head[s]);
    for (int e = 0; e < LqEntries; e++) begin
      lq_hit[s][e] = st_valid_q[s] && lq_younger[s][e] && lq_valid_q[e] && (lq_addr_q[e] == st_addr_q[s]) && (|(lq_mask_q[e] & st_mask_q[s]));
    end
    lq_high[s]       = lq_hit[s] & ~lq_below_head[s];
    lq_high_below[s] = lq_high[s] << 1;
    lq_all_below[s]  = lq_hit[s] << 1;
    for (int k = 0; k < LQ_IDX; k++) begin
      lq_high_below[s] |= lq_high_below[s] << (1 << k);
      lq_all_below[s]  |= lq_all_below[s] << (1 << k);
    end
    lq_sel[s] = (|lq_high[s]) ? (lq_high[s] & ~lq_high_below[s]) : (lq_hit[s] & ~lq_all_below[s]);
    for (int e = 0; e < LqEntries; e++) begin
      viol_idx_d[s] |= LQ_IDX'(e) & {LQ_IDX{lq_sel[s][e]}};
    end
  end
end

always_ff @(posedge clk_i or negedge rst_n_i) begin
  if (!rst_n_i) begin
    ld_valid_q <= '0;
    st_valid_q <= '0;
    sq_valid_q <= '0;
    lq_valid_q <= '0;
    sq_sel_q   <= '0;
  end else begin
    ld_valid_q <= ld_valid_i;
    st_valid_q <= st_valid_i;
    sq_sel_q   <= sq_sel_d;
    sq_valid_q <= sq_valid_q & ~sq_free_i;
    lq_valid_q <= lq_valid_q & ~lq_free_i;
    for (int s = 0; s < NumStore; s++) begin
      if (st_valid_q[s]) begin
        sq_valid_q[st_idx_q[s]] <= 1'b1;
      end
    end
    for (int l = 0; l < NumLoad; l++) begin
      if (ld_valid_q[l]) begin
        lq_valid_q[ld_idx_q[l]] <= 1'b1;
      end
    end
  end
end

always_ff @(posedge clk_i) begin
  ld_addr_q     <= ld_addr_i;
  ld_mask_q     <= ld_mask_i;
  ld_idx_q      <= ld_idx_i;
  ld_sq_head_q  <= ld_sq_head_i;
  ld_sq_tail_q  <= ld_sq_tail_i;
  st_addr_q     <= st_addr_i;
  st_mask_q     <= st_mask_i;
  st_data_q     <= st_data_i;
  st_idx_q      <= st_idx_i;
  st_lq_head_q  <= st_lq_head_i;
  st_lq_tail_q  <= st_lq_tail_i;
  mask_q        <= ld_mask_q;
  unknown_q     <= unknown_d;
  fwd_data_q    <= fwd_data_d;
  fwd_unknown_q <= unknown_q;
  viol_idx_q    <= viol_idx_d;
  for (int l = 0; l < NumLoad; l++) begin
    fwd_hit_q[l]  <= full[l];
    fwd_wait_q[l] <= (|sq_sel_q[l]) && !full[l];
  end
  for (int s = 0; s < NumStore; s++) begin
    viol_valid_q[s] <= |lq_hit[s];
  end
  for (int e = 0; e < SqEntries; e++) begin
    for (int s = 0; s < NumStore; s++) begin
      if (st_valid_q[s] && st_idx_q[s] == SQ_IDX'(e)) begin
        sq_addr_q[e] <= st_addr_q[s];
        sq_mask_q[e] <= st_mask_q[s];
        sq_data_q[e] <= st_data_q[s];
      end
    end
  end
  for (int e = 0; e < LqEntries; e++) begin
    for (int l = 0; l < NumLoad; l++) begin
      if (ld_valid_q[l] && ld_idx_q[l] == LQ_IDX'(e)) begin
        lq_addr_q[e] <= ld_addr_q[l];
        lq_mask_q[e] <= ld_mask_q[l];
      end
    end
  end
end

assign fwd_hit_o     = fwd_hit_q;
assign fwd_wait_o    = fwd_wait_q;
assign fwd_unknown_o = fwd_unknown_q;
assign fwd_data_o    = fwd_data_q;
assign viol_valid_o  = viol_valid_q;
assign viol_idx_o    = viol_idx_q;
"""
