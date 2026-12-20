# Transfer Logic Diagram Brief (for AI image)

## Purpose
Draw one logic image that lets users compare all current transfer modes and understand when each mode triggers, how sources and destinations are chosen, and special constraints.

## Entities and fields
- Article (12-digit string)
- OM (organization unit)
- Site (store)
- RP Type: ND or RF
- SaSa Net Stock, Pending Received, Safety Stock, MOQ
- Last Month Sold Qty, MTD Sold Qty, Last 2 Month Sold Qty
- Effective Sold Qty = Last Month Sold Qty + MTD Sold Qty
- Total Available = SaSa Net Stock + Pending Received
- Floor body (v2.32.0, dual): Safety Stock (default, from upload file) OR Turnday floor
  - Turnday floor = ceil(Daily Sold Rate x N days), N user-selectable 3-60 (default 14)
  - Daily Sold Rate = Effective Sold Qty / coverage days; coverage days = last-month calendar days + MTD as-of date day-of-month (user inputs the MTD data date, usually T-1; e.g. Aug 15 -> July 31 + 15 = 46 days)
  - When Turnday is selected, the Safety Stock column value is REPLACED by the Turnday floor before logic runs (original preserved in Original Safety Stock); zero-sales SKUs get floor = 0
- Target (optional, for F/F2/F3/NST modes)
- ALL (optional, for E1/E1b/E2 modes)
- Type (optional, for B2/B2a/B2L/B2La/B3/B3a/B3L/B3La/E1b modes)

## Global (all modes) rules
1. ND store can only be SOURCE, never DESTINATION — exceptions: ND1/ND2/ND3/ND4 (ND mutual transfer) and F/F2/F3/NST (ND stores with Target > 0 can receive).
2. Highest Effective Sold Qty RF store is protected from being a SOURCE.
3. A site that is a SOURCE for a SKU cannot also be a DESTINATION for that SKU (no dual role).
4. Same site cannot transfer to itself.
5. For B2/B2a/B2L/B2La/B3/B3a/B3L/B3La only: if a Type=M (Mix) source store has higher total sales than destination store, the match is blocked.
  - Total sales = Last Month Sold Qty + MTD Sold Qty
6. Matching priority order (core flow, v2.11.3 optimized):
   - **C mode**: ND source -> Priority Zero Replenishment (highest priority for zero-stock stores)
   - ND source -> Emergency Replenishment
   - ND source -> Potential Replenishment
   - **C1 mode**: RF Surplus source -> Priority Zero Replenishment (sorted by transferable_qty desc)
   - RF Surplus source -> Emergency Replenishment
   - RF Surplus source -> Potential Replenishment
   - **B Special (B2/B2a/B3/B3a)**: RF Surplus > Local Full Transfer > RF Enhanced
   - **C mode**: RF Surplus source -> Priority Zero Replenishment
   - **C1 mode**: RF Enhanced source -> Priority Zero Replenishment
   - RF Enhanced source -> Emergency Replenishment
   - RF Enhanced source -> Potential Replenishment
   - **C mode**: RF Enhanced source -> Priority Zero Replenishment
   - (Mode C/C2) RF source -> Priority Zero Replenishment (legacy fallback)
   - (Mode F/F2) Target priority matching (ND/RF can receive)
   - (Mode 精簡SKU) RF-to-RF matching (min 2 pieces) -> optional D001 fallback (same-OM mode; default on)
   - **Key changes v2.11.3**: 
     - C mode: Priority Zero Replenishment now served at EACH source priority level (before Emergency/Potential)
     - B Special: RF Surplus matched BEFORE Local Full Transfer (was reversed)
     - C1 mode: explicit Priority Zero rounds for RF Surplus then RF Enhanced
7. **Post-processing (all modes except D/D2 and BAL)**: after all matching, single-piece transfer lines (Transfer Qty = 1) are eliminated:
   - Strategy A (Rebalance): take 1 piece from another destination with qty ≥3 in same source group, making the 1-piece line become 2.
   - Strategy B (Merge): if no donor ≥3, merge the 1-piece into the highest-sales destination in the group (measured by Last Month Sold Qty + MTD Sold Qty), then remove the 1-piece record.
   - Exception: if the source store has only 1 transferable piece for that SKU in total, the single-piece line is preserved.
   - **Cap guard (v2.36.0)**: post-processing "+1" boosts (A1/ND4 avoid-1-remainder) must not push a source's cumulative outgoing above its transferable qty (stock minus safety, policy cap included). The largest boost that fits is applied; a boost that would exceed the cap is skipped. Violations would otherwise lower the store below its safety stock without any report/QC warning.
8. **Floor body (v2.32.0, applies to ALL 31 modes)**: the system has two interchangeable floor bodies, orthogonal to mode selection (2 bodies x 31 modes):
   - Safety body (default): floor = uploaded Safety Stock. Behavior identical to v2.31.
   - Turnday body: floor = ceil(Daily Sold Rate x N days). Every Safety Stock touchpoint switches basis automatically: source floor (Total Available - S -> Total Available - T), source eligibility (Total Available > S -> > T), Emergency/Potential target (S -> T), Priority Zero target (max(S*0.5, 3) -> max(T*0.5, 3)), receive caps (max(S*2, 3) -> max(T*2, 3)), simplified-SKU cap (max(S*2, last-2-month sales*2) -> max(T*2, ...)).
   - Fixed keep-stock floors NOT affected by body: C1 (net stock > 2), F3 (keep 2), NST (keep >= 2 + 75% cap), ND3/ND4 (keep 3), BAL (fixed limit N, ignores Safety/Turnday).
9. **Priority Sites / 關注優先店舖 (v2.39.0, optional cross-mode modifier)**: after uploading the file, the user may type or paste a list of Site Codes (newline/comma/semicolon/space delimited; auto-reconciled against `df['Site']`):
   - **Source protection (all modes)**: priority sites are excluded from `sources` before matching (including E2 Phase 3 C-fallback and Simplified SKU D001 returns).
   - **Destination boost**: priority sites are matched ahead of all non-priority destinations at every source tier (general/B-special/C2/D2 promote them to priority 0; E1/E1b/E2/ND1-ND4/Simplified SKU place them first in list order; F/F2/F3/NST prioritize them within each tier and gap-fill). Single-piece post-processing will not merge a priority site's 1-piece transfer into a non-priority site.
   - **OM rules unchanged**: follows the selected mode's existing same-OM or cross-OM (HD/Windy) constraints.
   - **Zero impact when empty**: leaving the input blank preserves 100% of existing 31-mode behavior.

## Destination types (labels used in output)
- Emergency Replenishment: SaSa Net Stock = 0 and Effective Sold Qty > 0
- Potential Replenishment: Total Available < Safety Stock and highest Effective Sold Qty
- Priority Zero Replenishment: Total Available <= threshold (Mode C1 configurable, default 1)
- B2/B3 special destinations (Type T / Type M):
  - Type T High Sales, Type M High Sales
  - Type T Safety, Type M Safety
- E Mode Reception: RF stores, cap = Safety Stock * 2 (E1/E1b/E2 modes)
- F Mode Target Reception: Target priority (F/F2/F3 modes, ND/RF can receive)
- NST Mode Target Reception: Target priority (NST mode, ND/RF can receive)
- ND Emergency Replenishment (ND1/ND2 mode)
- ND Potential Replenishment (ND1/ND2 mode)
- ND3 Zero-Fill Reception (ND3 mode)
- ND4補0接收(有銷量): zero-stock ND stores with sales records (ND4 mode)
- 精簡SKU接收: RF stores, cap = Max(Safety×2, Last2Month×2)
- 平衡庫存接收: RF stores with Total Available < N (default 10), needed = N - Total Available; sales and Safety ignored
- 退回D001: leftover surplus return

## Source types (labels used in output)
- ND Transfer
- ND Clearance Transfer (Mode D/D2)
- RF Surplus Transfer
- RF Enhanced Transfer
- B2/B3 extra: Local Store Full Transfer (Type L with low sales)
- E Mode Forced Transfer (E1/E1b/E2 modes)
- F Mode ND Transfer / F Mode RF Transfer / F3 Mode RF Transfer(Retain 2) (F/F3 mode)
- NST Mode ND Transfer / NST Mode RF Transfer (NST mode)
- ND Smart Transfer (ND1/ND2 mode)
- ND3 Smart Transfer (Retain 3) (ND3 mode)
- ND4轉出(保留3件) / ND4轉出(無銷量全轉) (ND4 mode)
- 精簡SKU ND轉出 / 精簡SKU RF轉出 (Simplified SKU modes)
- 平衡庫存RF轉出: RF stores with Total Available > N, transferable = min(Total - N, Net Stock) (BAL mode)
- 精簡SKU(退D001) 退回D001 (Simplified SKU Return to D001 mode)

---

# Mode Overview (31 Modes: A, A1, B, B2, B2a, B2L, B2La, B3, B3a, B3L, B3La, C, C1, C2, D, D2, E1, E1b, E2, F, F2, F3, NST, BAL, ND1, ND2, ND3, ND4, 精簡SKU(限同OM), 精簡SKU(跨OM), 精簡SKU(退D001))

## Mode A: Conservative
- Source rules: RF Surplus Transfer, **plus ND stores (full net stock, no percentage cap)**
- Transferable qty:
  - Base = Total Available - Safety Stock
  - Cap = max(20% of Total Available, 2)
  - Actual = min(Base, Cap, SaSa Net Stock)
- **Single-piece bump (v2.11.1)**: if Actual=1 and remaining stock after 1-piece transfer >= 3, bump to 2 with safety stock relaxed by -1 (mathematically equivalent to original safety check)
- Destination rules: Emergency Replenishment, Potential Replenishment
- Goal: stable operations, strict safety stock protection

## Mode A1: Conservative (No 1 Remainder)
- Inherits all Mode A rules (RF Surplus Transfer, 20% cap, min 2, safety stock protection)
- **Additional: Avoid exactly 1 remaining at source store**
  - During matching (`_adjust_a1_remainder`): if final_remaining == 1, try `transfer_qty + 1` (if source has capacity and dest can accept target_qty+1), else `transfer_qty - 1` if > 1
  - Post-processing (`optimize_a1_avoid_one_remainder`): after all matching, if any source ends with exactly 1 remaining, add +1 to the best destination line (highest sales, capped at target_qty+1); the boost never exceeds the source's transferable qty (v2.36.0 guard, same as the matching-time check)
- ND Shop not forced to 0, only eliminates "exactly 1" remainder
- Goal: conservative transfer while avoiding 1-piece tail at source

## Mode B: Enhanced
- Source rules: RF Surplus + RF Enhanced, **plus ND stores (full net stock)**
- Transferable qty:
  - Base = Total Available - Safety Stock
  - Cap = max(50% of Total Available, 2)
  - Actual = min(Base, Cap, SaSa Net Stock)
- Destination rules: Emergency Replenishment, Potential Replenishment
- `RF Enhanced` label only appears when Pending Received > 0; with pure net stock the base (`net - Safety`) always keeps Safety intact
- Goal: aggressive transfers, allow below safety stock when there is inbound stock

## Mode B2: Enhanced Plus
- Source rules:
  1. ND: full transfer
  2. Type=L and max(Last Month Sold Qty, MTD Sold Qty) <= 2: full transfer (even RF)
  3. Other RF: follow Mode B cap (50%)
  4. Type=M source blocked if source total sales > destination total sales
     - Total sales = Last Month Sold Qty + MTD Sold Qty
- Destination rules:
  - RF only; cap = Safety Stock * 2; track cumulative received
  - Priority order (labels 3–4 are computed but **never matched**; only P1→P1/P2 and P2→P1/P2 rounds run):
    1) Type T by highest sales
    2) Type M by highest sales
    3) Type T by highest Safety Stock — currently never matched
    4) Type M by highest Safety Stock — currently never matched
  - Consequence: zero-sales T/M stores, Type=L and other types never receive, even at zero stock
- Destination labels: Type T High Sales, Type M High Sales, Type T Safety, Type M Safety
- Goal: stronger rebalancing with Type=L exception

## Modes B2a / B2L / B2La (same-OM variants of B2)
- **B2a**: B2 + Type=T stores cannot be sources
- **B2L**: B2 + Type=L low-sales sources retain 2 pieces instead of full transfer
- **B2La**: B2L + Type=T stores cannot be sources

## Mode B3: Enhanced Plus Cross-OM
- Same source/destination logic as Mode B2
- Grouping differs: allow cross-OM matching
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations
  - Windy source can only transfer to Windy destinations
- Also keeps B2 Mix guard rule (Type=M high-sales source cannot transfer to lower-sales destination)
- Goal: cross-OM enhanced transfers with Type=L exception

## Modes B3a / B3L / B3La (cross-OM variants of B3)
- **B3a**: B3 + Type=T stores cannot be sources
- **B3L**: B3 + Type=L low-sales sources retain 2 pieces instead of full transfer
- **B3La**: B3L + Type=T stores cannot be sources

## Mode C: Priority Zero Stock
- Source rules: RF Surplus + RF Enhanced, **plus ND stores (full net stock)**
- Special destination trigger: Total Available <= 1
  - Target Qty = max(Safety Stock * 0.5, 3)
  - Needed Qty = Target Qty - Total Available
- Transferable qty cap: 30% of Total Available
  - Absolute cap: configurable via sidebar slider (3~10, default 3), shared with C1/C2
  - Upper limit = max(1, min(30% × TA, configurable_ceiling))
- Destination rules: Priority Zero + Emergency + Potential
- Track cumulative received to reach targets
- Goal: focus on near-zero stock stores

## Mode C1: Priority Zero Stock (Configurable Threshold + Ceiling)
- Source rules: same as Mode C (RF Surplus + RF Enhanced), but stricter:
  - Pre-condition: `SaSa Net Stock > 2` (vs C's `total_available > Safety Stock`)
  - Minimum transferable: 2 units (vs C's 1 unit)
  - Sources with transferable qty < 2 are skipped
  - Source priority: sorted by transferable qty descending (largest sources first)
- Transferable qty cap per source:
  - Ratio cap: 30% of Total Available
  - Absolute cap: configurable via sidebar slider (3~10, default 3)
  - Upper limit = max(2, min(30% × TA, configurable_ceiling))
- Destination rules: **only** total_available <= threshold (configurable via sidebar, default=1)
  - Threshold N is set via UI (st.number_input, range 0-100, default 1)
  - Does NOT fall back to Emergency or Potential Replenishment
  - Target Qty = max(Safety Stock * 0.5, 3)
  - Needed Qty = Target Qty - Total Available
- Grouping: by Article + OM (same as C)
- Goal: precise zero/low-stock replenishment only, without triggering general shortage logic. Higher ceiling = fewer source stores required per SKU.

## Mode C2: Cross-OM Priority Zero
- Same source/destination logic as Mode C (including configurable ceiling via sidebar slider)
- Grouping differs: group by Article only (allow cross OM matching)
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations
  - Windy source can only transfer to Windy destinations
- Goal: cross-OM zero stock replenishment

## Mode D: Clearance
- Source rules:
  - **All ND stores: full net stock transfer** — label `ND Clearance Transfer` when Last Month + MTD = 0, otherwise `ND Transfer` (ND with sales is still cleared; only D2 skips it)
  - RF sources follow **Mode B** (50% cap, min 2, can dip below safety), not Mode A
- Special rule: avoid 1-piece remainder after transfer
  - If remaining stock would be 1, adjust transfer +/-1 to leave 0 or >=2
- Destination rules: same as Mode A
- Goal: clear ND dead stock without leaving 1 piece

## Mode D2: Clearance (ND Only)
- Source rules:
  - **Only ND** with Last Month Sold Qty = 0 and MTD Sold Qty = 0: full transfer
  - Source label: ND Clearance Transfer
  - **RF stores do NOT transfer out at all** (RF is receive-only)
  - ND with sales records (Last Month > 0 or MTD > 0): also skipped
- Special rule: same avoid 1-piece remainder as Mode D
- Destination rules: same as Mode D (Emergency + Potential Replenishment)
- **Optional UI toggle (3 choices)**: receiving store strategy
  - `"unlimited"` (default): unlimited receiving stores, normal target_qty; uses `_dests_d_mode()` + `match_general_mode()`
  - `"2site_original"`: max 2 receiving stores per source, normal target_qty; uses `_dests_d_mode()` + `match_d2_mode()`
  - `"2site_optimized"`: max 2 receiving stores per source, target_qty × 2 (200%) to compensate; uses `_dests_d2_mode()` + `match_d2_mode()`
- Grouping: same OM only (Article + OM)
- Goal: clear ND dead stock, RF stores only receive, never transfer out

## Mode E1: Force Transfer (Same OM Only)
- Only items marked ALL in input file are processed (case-insensitive)
- Force transfer all available stock for marked items
- **Same OM only**: transfer and receive sites must be in same OM
- ND stores remain source-only
- Reception cap: Safety Stock * 2 (RF stores only)
- Special OM/HD rules: HD stores cannot transfer to HA/HB/HC
- Goal: mandatory transfers for flagged items (same OM only)

## Mode E1b: Force Transfer (Same OM + Priority Type)
- Same transfer logic as E1: only items marked ALL, same OM only
- Reception priority follows B2 mode:
  - Type T (tourist area) by highest sales
  - Type M (mixed type) by highest sales
  - Type T by highest Safety Stock
  - Type M by highest Safety Stock
- Reception cap: Safety Stock * 2 (RF stores only)
- Special OM/HD rules: HD stores cannot transfer to HA/HB/HC
- Goal: mandatory transfers for flagged items (same OM only, priority type reception)

## Mode E2: Force Transfer (Cross OM)
- Only items marked ALL in input file are processed (case-insensitive)
- Force transfer all available stock for marked items
- **Cross OM allowed**: priority same OM, but can cross OM
- ND stores remain source-only
- Reception cap: Safety Stock * 2 (RF stores only)
- Special OM/HD rules: HD stores cannot transfer to HA/HB/HC
- Phase 3 fallback: if receiving OMs have no E-mode transfer sources, fall back to C-mode logic
- Goal: mandatory transfers for flagged items (cross-OM capable)

## Mode F: Target Optimization
- Source rules:
  - ND: full transfer (unless Target > 0 set for that site — then site becomes receiver)
  - RF: can transfer (protect highest sales store)
- Destination priority:
  1. Sites with Target > 0: receive exactly Target Qty (cross-OM allowed; regardless of ND/RF type, regardless of current stock or pending received)
  2. Sites with Total Available <= 1: zero stock replenishment logic (RF only; **same-OM only** — the C-mode fallback does not cross OM boundaries)
- Grouping: by Article only (allow cross-OM)
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations
  - Windy source can only transfer to Windy destinations
- Key change: Target Qty is used directly as needed_qty (no subtraction of current stock or pending); ND stores with Target can receive
- **New v2.23.0**: Optional "fulfill small targets first" checkbox — when checked, Priority-1 destinations are sorted by needed_qty ASC (smallest target first); post-match gap filling allocates leftover source stock to still-unfilled destinations; Excel output includes a "Target達成分析" sheet
- **Target達成分析 scope (v2.36.0)**: the sheet counts only user-set target destinations (F模式目標接收 / F指定模式目標接收 / NST模式目標接收). System-generated 重點補0 auto targets are excluded — their shortfall is defined as target − total available (stock + pending) and is reported in the 調貨缺口分析 sheet. This keeps the two sheets consistent (no more "fulfilled in gap report, unmet in target report").
- Goal: Target-driven allocation, zero stock replenishment for non-Target RF sites

## Mode F2: Target-Only Optimization
- Source rules:
  - ND: full transfer (unless Target > 0 set for that site — then site becomes receiver)
  - RF: can transfer (protect highest sales store)
  - **Global Target protection**: if a store has Target > 0 on ANY article, all of its SKUs are excluded as sources
- Destination priority:
  1. Sites with Target > 0: receive exactly Target Qty (cross-OM allowed; regardless of ND/RF type, regardless of current stock or pending received)
  2. Non-Target sites do not receive
- Grouping: by Article only (allow cross-OM)
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations (default behavior)
  - **HD transfer option (configurable)**: when `f2_allow_hd_transfer=True`, HD sources CAN transfer to HA/HB/HC destinations, but are sorted at the lowest priority tier (hd_penalty=10 added to sort key), only used when all other sources are insufficient
  - Windy source can only transfer to Windy destinations
  - **Windy source priority**: when a Windy store has Target (is a destination group), Windy sources without Target are prioritized over non-Windy sources (windy_penalty=5 added to sort key); non-Windy sources are only used when Windy sources are insufficient
- Key change: Target Qty is used directly as needed_qty (no subtraction of current stock or pending); ND stores with Target can receive
- **New v2.23.0**: Optional "fulfill small targets first" checkbox — when checked, Priority-1 destinations are sorted by needed_qty ASC; post-match gap filling allocates leftover source stock to still-unfilled destinations; Excel output includes a "Target達成分析" sheet
- Goal: Target-only allocation, concentrate transfer to designated stores

## Mode F3: Targeted Zero-Fill (目標性補0)
- Source rules:
  - ND: full transfer (unless Target > 0 set for that site — then site becomes receiver)
  - RF: can transfer (protect highest sales store)
  - **Global Target protection**: if a store has Target > 0 on ANY article, all of its SKUs are excluded as sources
  - **RF retain 2 units**: transferable_qty = max(net_stock - 2, 0); net_stock > 2 required
  - **RF sort**: highest stock first → lowest sales second (different from F2)
- Destination priority:
  1. Sites with Target > 0: receive exactly Target Qty (cross-OM allowed; regardless of ND/RF type, regardless of current stock or pending received)
  2. Non-Target sites do not receive
- Grouping: by Article only (allow cross-OM)
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations (default behavior)
  - **HD transfer option (configurable)**: when enabled, HD sources CAN transfer to HA/HB/HC at lowest priority (hd_penalty=10)
  - Windy source can only transfer to Windy destinations
  - **Windy source priority**: when a Windy store has Target, Windy sources prioritized over non-Windy (windy_penalty=5)
  - **RF cross-OM no penalty**: same OM and cross-OM RF sources have equal tier priority (only ND=tier0, RF=tier1)
- Key differences from F2:
  - RF transferable_qty = max(net_stock - 2, 0) instead of net_stock
  - RF sort by highest stock first (not lowest sales first)
  - RF cross-OM no tier downgrade (both same-OM and cross-OM RF are tier 1)
- **New v2.23.0**: Optional "fulfill small targets first" checkbox — when checked, Priority-1 destinations are sorted by needed_qty ASC; post-match gap filling allocates leftover source stock to still-unfilled destinations; Excel output includes a "Target達成分析" sheet
- Goal: Target-only allocation with RF minimum stock preservation and cross-OM fairness

## Mode NST: New Shop Target Transfer (New Shop Target調貨)
- Inherits all F2 rules (Target-only reception, HD transfer option, Windy target priority, global Target-store source protection)
- Source rules:
  - ND: full transfer (unless Target > 0 set for that site)
  - RF: strict new constraints:
    - **Retain ≥2**: transferable_qty = min(int(net_stock * 0.75), net_stock - 2)
    - **75% cap**: max transfer is 75% of net_stock
    - **Min stock 3**: skip if net_stock < 3 (not qualified to be a source)
    - Protect highest sales store (same as F2)
    - Sort by lowest effective_sold_qty first (same as F2)
- Destination priority:
  1. Sites with Target > 0: receive exactly Target Qty (cross-OM allowed; regardless of ND/RF type, regardless of current stock or pending received)
  2. Non-Target sites do not receive
- **New UI option**: Per-SKU source shop limit (10/20/unlimited)
  - Limits the total number of distinct source stores that can transfer out for a given Article
  - Enforced during matching: once N unique source sites are used, new sources are skipped
  - Already-admitted sources can continue transferring to new destinations
- Grouping: by Article only (allow cross-OM)
- Extra constraints:
  - HD source cannot transfer to HA/HB/HC destinations (default behavior)
  - **HD transfer option (configurable)**: when enabled, HD sources CAN transfer to HA/HB/HC at lowest priority (hd_penalty=10)
  - Windy source can only transfer to Windy destinations
  - Windy target priority: Windy sources without Target are prioritized over non-Windy sources (windy_penalty=5)
- Optional "fulfill small targets first" checkbox — when checked, Priority-1 destinations sorted by needed_qty ASC
- Post-match gap filling allocates leftover source stock to still-unfilled destinations
- **Key difference from F2/F3**: Target fulfillment not guaranteed at 100% due to strict RF constraints; this is accepted behavior
- Source labels: NST模式ND轉出, NST模式RF轉出
- Dest labels: NST模式目標接收
- Goal: Target-only allocation with tightly controlled RF transfer limits, multi-store per SKU support

## Mode ND1: ND Same-OM Transfer
- Breaks global "ND cannot receive" rule: ND stores can transfer to each other
- Same OM only (grouped by Article + OM)
- Source: ND stores sorted by 2-month sales ascending (0 sales first); highest-sales ND protected
- Destination priority:
  1. RF Emergency: zero stock + has sales record
  2. ND Potential: sorted by 2-month sales descending; cap = 2 × (Last Month + MTD); 0-sales ND cannot receive
- Can configure max receive sites per source: 优先1间 / 最多2间 / 不限制
- Goal: ND intelligent rebalancing within same OM

## Mode ND2: ND Cross-OM Transfer
- Inherits all ND1 logic, but allows cross-OM matching
- Windy source can only transfer to Windy stores
- HD source cannot transfer to HA/HB/HC
- Goal: ND intelligent cross-OM rebalancing

## Mode ND3: ND Same-OM Zero-Fill (補0)
- Source rules:
  - ND stores with SaSa Net Stock > 3 (retain 3)
  - Transferable = SaSa Net Stock - 3
  - Highest-sales ND store protected
  - Sort by 2-month sales ascending (0 sales first)
- Destination rules:
  - ONLY ND stores with SaSa Net Stock == 0
  - Target Qty = max(Safety Stock * 0.5, 3) (like C1)
  - Sort by 2-month sales descending
- Same OM only (Article + OM grouping)
- Uses nd_mode strategy (same pairing logic as ND1)
- Can configure max receive sites per source
- Goal: precise zero-stock ND store replenishment with stock preservation

## Mode ND4: ND Same-OM Zero-Fill with Sales Record Filter (補0及有銷售記錄)
- Source rules:
  - Two cases based on source store sales history:
    1. **Zero-sales source** (Last Month + MTD == 0): no retention, transfer all SaSa Net Stock (net_stock > 0 required)
    2. **With-sales source** (Last Month + MTD > 0): retain 3 pieces, same as ND3 (net_stock > 3, transferable = net_stock - 3)
  - Highest-sales ND store protected
  - Sort by 2-month sales ascending (0 sales first)
- Destination rules:
  - ND stores with SaSa Net Stock == 0
  - ADDITIONAL: Last Month Sold Qty + MTD Sold Qty > 0 (sales record required)
  - Target Qty = max(Safety Stock * 0.5, 3)
  - Sort by 2-month sales descending
- Same OM only (Article + OM grouping)
- Uses nd_mode strategy (same pairing logic as ND1)
- Can configure max receive sites per source
- Goal: precise zero-stock ND store replenishment restricted to stores with sales history, with optimized zero-sales source transfer

## Mode 精簡SKU(限同OM): Simplified SKU - Same OM
- Source rules:
  1. ND: full transfer (all SaSa Net Stock)
  2. RF: transfer surplus beyond Cap
     - Cap = Max(Safety Stock × 2, Last 2 Month Sold Qty × 2)
     - Transferable = min(Total Available - Cap, SaSa Net Stock)
     - Protect highest sales store
- Destination rules:
  - RF stores only
  - Receive Cap = Max(Safety Stock × 2, Last 2 Month Sold Qty × 2)
  - Minimum 2 pieces per transfer (reference C1 mode)
- Leftover: configurable in the sidebar (default returns to D001)
  - `退回 D001（預設）`: all unmatched surplus returns to D001 (no quantity limit)
  - `不退 D001（留在店舖）`: no D001 recommendations are generated; leftover stays in the source store
  - Does not apply to 精簡SKU(跨OM) or 精簡SKU(退D001)
  - In both options, a remainder of 1 and sources with Supply source = 1/4 never return to D001
- Grouping: by Article + OM (same OM only)
- Source labels: 精簡SKU ND轉出, 精簡SKU RF轉出
- Dest labels: 精簡SKU接收, 退回D001
- Goal: SKU rationalization within same OM

## Mode 精簡SKU(跨OM): Simplified SKU - Cross OM
- Same source/destination logic as 精簡SKU(限同OM)
- Grouping differs: allow cross-OM matching
- Extra constraints:
  - Windy source can only transfer to Windy destinations
  - HD source cannot transfer to HA/HB/HC destinations
- Goal: SKU rationalization across OMs

---

# Diagram layout suggestion (single image)

1. Start block: Input Excel -> Data validation -> Compute derived fields
2. Common Rules block (ND only source, protect highest RF, no dual role)
3. Split into modes A, A1, B, B2, B2a, B2L, B2La, B3, B3a, B3L, B3La, C, C1, C2, D, D2, E1, E1b, E2, F, F2, F3, NST, BAL, ND1, ND2, ND3, ND4, 精簡SKU(限同OM), 精簡SKU(跨OM), 精簡SKU(退D001) (parallel columns, 31 modes total)
4. For each mode, show:
   - Source criteria
   - Transfer caps
   - Destination criteria
   - Special constraints (if any)
5. Merge to: Matching Priority Order -> Output Recommendations

# Visual keywords to include in image
- ND source-only
- RF highest sales protected
- No dual role source/destination
- Priority matching order list
- Post-processing: eliminate single-piece (qty=1) transfer lines in all modes **except D/D2 and BAL**; size-increasing boosts (A1/ND4 avoid-1-remainder) are capped by the source transferable qty (v2.36.0)
- Special rules: 
  - B2/B2a/B2L/B2La/B3/B3a/B3L/B3La Type=L exception (full transfer or retain 2)
  - B2a/B2La/B3a/B3La Type=T no-source restriction
  - B2/B2a/B2L/B2La/B3/B3a/B3L/B3La Mix high-sales guard
  - C2 cross-OM + HD/Windy
  - D/D2 avoid 1 remainder
  - D2 ND-only source (RF receive-only)
  - E1 same OM only + ALL column force transfer
  - E1b same OM + priority type reception
  - E2 cross-OM + ALL column force transfer
  - F Target priority (ND/RF can receive; Target Qty is ADDITIONAL, not top-up to target)
  - F2/F3/NST Target-only reception (ND/RF can receive; Target Qty is ADDITIONAL; global Target-store source protection)
   - ND1/ND2 ND mutual transfer (breaks ND-no-receive rule)
    - ND3 ND same-OM zero-fill (retain 3, only 0-stock ND dest, like C1)
    - ND4 ND same-OM zero-fill with sales filter (like ND3 but only receive stores with sales history)
   - 精簡SKU(限同OM) surplus beyond Cap + optional D001 fallback (default on)
   - 精簡SKU(跨OM) cross-OM + HD/Windy + D001 fallback
   - 精簡SKU(退D001) all surplus directly returns to D001, no RF receive pairing
   - BAL stock-level balancing (sales-agnostic demand): D001 OOS gate, fixed cap N (default 10), ND cannot receive/full transfer, same OM, donors sorted by Turnday desc (zero sales first), max 2 destinations per donor per turn (round-robin), 1-piece transfers retained

## Mode 精簡SKU(退D001): Simplified SKU - Return All to D001
- source_method: `_sources_simplified_sku` (reuse existing)
- strategy: `simplified_sku_return_d001`
- Source rules:
  1. ND: full transfer (all SaSa Net Stock)
  2. RF: transfer surplus beyond Cap
     - Cap = Max(Safety Stock × 2, Last 2 Month Sold Qty × 2)
     - Transferable = min(Total Available - Cap, SaSa Net Stock)
     - Protect highest sales store
- **No RF receive pairing**: all transferred quantities directly return to D001
- **No store-to-store matching at all** (no cross-OM logic, no Windy/HD rule)
- **Any source with exactly 1 transferable piece is skipped — both RF and ND** (the old "ND is exempt" statement was wrong)
- supply_source 1/4 excluded from return
- Source labels: 精簡SKU ND轉出, 精簡SKU RF轉出
- Dest labels: 退回D001
- Report includes additional "D001 Receive Qty" column (only this mode)
- Goal: SKU rationalization with all surplus returned to warehouse D001


## Mode BAL: Stock-Level Balancing (Sales-Agnostic)
- source_method: `_sources_balance_mode`; strategy: `balance_mode` (custom matcher)
- Version: v2.41.1
- Purpose: when D001 (central warehouse) is out of stock, balance store stock to a fixed unit cap, ignoring sales and Safety Stock for demand/excess calculation, while prioritizing slow-turning (high Turnday) donors and rotating after 2 destinations per turn.
- D001 gate: read `D001 Net Stock Qty (CM)` (preferred) or `D001 Stock Qty (CM)`:
  - SKU-level: if D001 stock > 0, skip the whole SKU (no recommendations).
  - If column missing / all empty: treat as D001 OOS and run normally.
- Cap parameter: `balance_limit` (1–100, default 10, UI in step 2).
- Turn rotation constant: `BALANCE_MAX_RECEIVE_SITES_PER_TURN = 2` (config.py).
- Source rules:
  1. ND (normal restriction): Net Stock > 0 → full Net Stock transfer, priority 1, Source Type `ND轉出`.
  2. RF: Total Available (Net + Pending) > N → transferable = min(Total - N, Net Stock), priority 2, Source Type `平衡庫存RF轉出`.
     - No highest-sales protection (any excess store can still ship).
     - Total = N → neither source nor destination.
  - Within each priority tier, sorted by `turnday_ratio` descending (`Total Available / Effective Sold Qty`; fallback `Last Month + MTD`; `<= 0` sales → `inf` shipped first), tie-broken by `-transferable_qty`, then `site`. Because coverage days is a file-wide constant, this matches exact Turnday descending without requiring `as_of_date`.
- Destination rules:
  - RF only; Total Available < N → needed = N - Total Available, priority 1, Destination Type `平衡庫存接收`.
  - Stores with Total ≥ N (including 10+ high-sales stores) have NO demand.
  - Sales and Safety ignored entirely (zero-sales stores below N still have demand).
  - Sorted by Total Available ascending (lowest first).
- Matching: same OM only; ND cannot receive; no dual role; process priority tiers in order (ND=1 then RF=2); within each tier, round-robin over sources (highest Turnday first) where each source serves at most 2 distinct destinations (lowest stock first) per turn before rotating to the next source; repeat rounds while transfers occur so stock is not stranded; transfer = min(source remaining, dest needed); allow qty 1.
- Post-processing: excluded from single-piece optimization (1-piece transfers kept so a 9-unit store can receive 1 to reach 10).
- Labels: Source `ND轉出` / `平衡庫存RF轉出`; Destination `平衡庫存接收`.
- Notes: source carries balance_limit; destination note shows `平衡上限N,已收X`.
- Quality checks: standard checks apply (cumulative transfer ≤ original stock / transferable; ND never receives; no dual role).
