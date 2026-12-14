# Dependence models on held-out games

Resolved games before the RFQ recording (2026-12-08 20:00 UTC). TRAIN: games before 2026-12-01 (5,483 games, 793,478 pairs). TEST: the last 7 days (507 games, 159,616 pairs). Score = mean log-likelihood per same-game pair of the observed outcome (both won / only one / neither) given the pre-game prices; higher is better. 'vs pooled' = difference from the frozen production method, x1000, with a 90% interval from resampling TEST games.

| pairs | n pairs | games | independent | pooled (frozen) | by sport | goals |
|---|---|---|---|---|---|---|
| all same-game pairs | 159,616 | 507 | -1.0175 (-12.9 [-15.8, -10.1]) | -1.0047 | -1.0039 (+0.7 [+0.3, +1.2]) | -1.0778 (-73.1 [-84.6, -59.9]) |
| soccer pairs the goals model covers | 133,520 | 405 | -1.0000 (-13.4 [-16.2, -10.7]) | -0.9866 | -0.9864 (+0.2 [-0.1, +0.5]) | -1.0740 (-87.4 [-101.7, -74.2]) |
| basketball | 19,833 | 37 | -1.1456 (+0.2 [-5.2, +5.7]) | -1.1457 | -1.1416 (+4.1 [+1.4, +6.6]) | -1.1457 (+0.0 [+0.0, +0.0]) |
| hockey | 2,884 | 50 | -0.9668 (-12.2 [-18.0, -6.6]) | -0.9546 | -0.9525 (+2.1 [+1.0, +3.2]) | -0.9546 (+0.0 [+0.0, +0.0]) |
| football | 3,337 | 14 | -1.0032 (-69.4 [-129.9, -15.4]) | -0.9338 | -0.9315 (+2.3 [-5.8, +10.7]) | -0.9338 (+0.0 [+0.0, +0.0]) |

Goals model vs pooled on soccer pairs, by pair class (TEST): the goals model's rho varies by game; shown are its average and spread across pairs, next to the single pooled value.

| class | pairs | pooled rho | goals rho mean | goals rho 10-90% | ll diff x1000 [90%] |
|---|---|---|---|---|---|
| draw_total | 3,098 | -0.17 | -0.24 | [-0.93, +0.39] | +16.2 [+13.4, +19.0] |
| side_side | 6,118 | +0.65 | +0.97 | [+0.97, +0.97] | -137.4 [-169.1, -109.7] |
| side_teamtotal | 43,255 | +0.40 | +0.76 | [+0.50, +0.97] | -50.9 [-57.7, -43.9] |
| side_total_dog | 27,289 | +0.15 | +0.50 | [-0.20, +0.97] | -126.2 [-156.2, -96.4] |
| side_total_fav | 2,355 | +0.05 | +0.33 | [-0.26, +0.97] | +2.6 [-29.5, +27.7] |
| teamtotal_teamtotal | 13,588 | +0.28 | +0.00 | [-0.00, +0.00] | -17.8 [-22.5, -12.9] |
| teamtotal_total | 35,233 | +0.51 | +0.78 | [+0.48, +0.97] | -143.0 [-172.8, -116.1] |
| total_total | 2,584 | +0.55 | +0.75 | [+0.55, +0.97] | +16.4 [+11.6, +21.3] |
