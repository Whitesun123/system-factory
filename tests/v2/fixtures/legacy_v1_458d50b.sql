BEGIN TRANSACTION;
CREATE TABLE approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    decision TEXT NOT NULL,
    actor TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL
);
INSERT INTO "approvals" VALUES(1,1,'approved','legacy-approver','looks right',1.797889887742873668e+09);
CREATE TABLE attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    step_id INTEGER NOT NULL REFERENCES steps(id),
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    n INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    detail TEXT NOT NULL DEFAULT '{}',
    started_at REAL NOT NULL,
    finished_at REAL
, iteration INTEGER);
INSERT INTO "attempts" VALUES(1,1,1,1,'succeeded',NULL,'{"seconds": 0.044}',1.797889874957382917e+09,1.79788987500944519e+09,NULL);
INSERT INTO "attempts" VALUES(2,3,1,1,'succeeded',NULL,'{"seconds": 0.015}',1.797889875073059321e+09,1.797889875095540523e+09,NULL);
INSERT INTO "attempts" VALUES(3,4,1,1,'succeeded',NULL,'{"seconds": 0.016}',1.7978898751445148e+09,1.797889875166135788e+09,NULL);
INSERT INTO "attempts" VALUES(4,5,1,1,'succeeded',NULL,'{"seconds": 0.202}',1.79788987521357894e+09,1.797889875423061133e+09,NULL);
INSERT INTO "attempts" VALUES(5,6,1,1,'succeeded',NULL,'{"seconds": 0.983}',1.797889875471591234e+09,1.797889876461170912e+09,NULL);
INSERT INTO "attempts" VALUES(6,7,1,1,'succeeded',NULL,'{"seconds": 0.941}',1.797889876509831667e+09,1.797889877458370923e+09,1);
INSERT INTO "attempts" VALUES(7,8,1,1,'succeeded',NULL,'{"seconds": 0.901}',1.797889877507197857e+09,1.797889878413793087e+09,1);
INSERT INTO "attempts" VALUES(8,9,1,1,'succeeded',NULL,'{"seconds": 0.158}',1.797889878463600397e+09,1.797889878627998353e+09,1);
INSERT INTO "attempts" VALUES(9,10,1,1,'succeeded',NULL,'{"seconds": 0.07}',1.797889878685322284e+09,1.797889878761799336e+09,1);
INSERT INTO "attempts" VALUES(10,11,1,1,'succeeded',NULL,'{"seconds": 0.895}',1.797889878812438012e+09,1.797889879713799238e+09,NULL);
INSERT INTO "attempts" VALUES(11,2,2,1,'succeeded',NULL,'{"seconds": 0.041}',1.797889879786109686e+09,1.79788987983517027e+09,NULL);
INSERT INTO "attempts" VALUES(12,13,2,1,'succeeded',NULL,'{"seconds": 0.016}',1.797889879901129007e+09,1.797889879923933506e+09,NULL);
INSERT INTO "attempts" VALUES(13,14,2,1,'succeeded',NULL,'{"seconds": 0.016}',1.797889879983331441e+09,1.797889880006528854e+09,NULL);
INSERT INTO "attempts" VALUES(14,15,2,1,'succeeded',NULL,'{"seconds": 0.195}',1.797889880061398745e+09,1.797889880270627499e+09,NULL);
INSERT INTO "attempts" VALUES(15,16,2,1,'succeeded',NULL,'{"seconds": 1.032}',1.797889880319826603e+09,1.797889881357718945e+09,NULL);
INSERT INTO "attempts" VALUES(16,17,2,1,'succeeded',NULL,'{"seconds": 0.833}',1.797889881409196138e+09,1.797889882249025106e+09,1);
INSERT INTO "attempts" VALUES(17,18,2,1,'succeeded',NULL,'{"seconds": 0.886}',1.797889882300324916e+09,1.797889883193129062e+09,1);
INSERT INTO "attempts" VALUES(18,19,2,1,'succeeded',NULL,'{"seconds": 0.456}',1.797889883243157863e+09,1.797889883705935955e+09,1);
INSERT INTO "attempts" VALUES(19,20,2,1,'succeeded',NULL,'{"seconds": 0.169}',1.797889883758113384e+09,1.797889883934855937e+09,1);
INSERT INTO "attempts" VALUES(20,17,2,1,'succeeded',NULL,'{"seconds": 0.829}',1.797889884022425889e+09,1.797889884858377696e+09,2);
INSERT INTO "attempts" VALUES(21,18,2,1,'succeeded',NULL,'{"seconds": 0.987}',1.797889884909446239e+09,1.797889885901828051e+09,2);
INSERT INTO "attempts" VALUES(22,19,2,1,'succeeded',NULL,'{"seconds": 0.544}',1.797889885958553076e+09,1.797889886508964539e+09,2);
INSERT INTO "attempts" VALUES(23,20,2,1,'succeeded',NULL,'{"seconds": 0.069}',1.797889886559701682e+09,1.797889886634744644e+09,2);
INSERT INTO "attempts" VALUES(24,21,2,1,'succeeded',NULL,'{"seconds": 0.987}',1.797889886696818829e+09,1.797889887690621138e+09,NULL);
INSERT INTO "attempts" VALUES(25,24,4,1,'succeeded',NULL,'{"seconds": 0.043}',1.797889887932997703e+09,1.797889887982223511e+09,NULL);
INSERT INTO "attempts" VALUES(26,25,4,1,'succeeded',NULL,'{"seconds": 0.016}',1.797889888047700882e+09,1.797889888070462226e+09,NULL);
INSERT INTO "attempts" VALUES(27,26,4,1,'succeeded',NULL,'{"seconds": 0.016}',1.797889888122631312e+09,1.797889888144446612e+09,NULL);
INSERT INTO "attempts" VALUES(28,27,4,1,'succeeded',NULL,'{"seconds": 0.2}',1.797889888192887545e+09,1.797889888399234772e+09,NULL);
INSERT INTO "attempts" VALUES(29,28,4,1,'failed','INJECTED transient fault on attempt 1 (demo fault injection)','{"retryable": true, "seconds": 0.0074350833892822266}',1.797889888460602046e+09,1.797889888474630356e+09,NULL);
INSERT INTO "attempts" VALUES(30,28,4,2,'failed','INJECTED transient fault on attempt 2 (demo fault injection)','{"retryable": true, "seconds": 0.008505582809448242}',1.797889888753719568e+09,1.79788988876872778e+09,NULL);
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    step TEXT,
    actor TEXT NOT NULL,
    message TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
INSERT INTO "events" VALUES(1,1,1.797889874819166661e+09,'info',NULL,'intake','Issue #1 received from sample:shipping: Free shipping not applied for orders of exactly $50','{}');
INSERT INTO "events" VALUES(2,2,1.797889874875412465e+09,'info',NULL,'intake','Issue #2 received from sample:bulk: Bulk discount not applied when ordering exactly 10 units','{}');
INSERT INTO "events" VALUES(3,1,1.797889874928840161e+09,'info',NULL,'orchestrator','State queued -> running: claimed by worker-23640-e0e216','{"from": "queued", "to": "running"}');
INSERT INTO "events" VALUES(4,1,1.797889874950357438e+09,'info','triage','orchestrator','Step ''triage'' started (role: triage, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(5,1,1.797889875002431393e+09,'info','triage','triage','Classified as bug (severity high, confidence 1.0)','{"scores": {"bug": 5, "feature": 0, "support": 0}}');
INSERT INTO "events" VALUES(6,1,1797889875.02901,'info','triage','orchestrator','Step ''triage'' succeeded on attempt 1 in 0.06s','{}');
INSERT INTO "events" VALUES(7,1,1.797889875043142319e+09,'info',NULL,'orchestrator','Pipeline for bug: triage -> requirements -> plan -> workspace -> reproduce -> coding -> testing -> review -> feedback -> quality_gate -> approval','{}');
INSERT INTO "events" VALUES(8,1,1.797889875065546274e+09,'info','requirements','orchestrator','Step ''requirements'' started (role: requirements, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(9,1,1.797889875113580227e+09,'info','requirements','orchestrator','Step ''requirements'' succeeded on attempt 1 in 0.03s','{}');
INSERT INTO "events" VALUES(10,1,1.797889875136410474e+09,'info','plan','orchestrator','Step ''plan'' started (role: architecture, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(11,1,1.797889875185270309e+09,'info','plan','orchestrator','Step ''plan'' succeeded on attempt 1 in 0.03s','{}');
INSERT INTO "events" VALUES(12,1,1.797889875206296682e+09,'info','workspace','orchestrator','Step ''workspace'' started (role: infra, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(13,1,1.797889875411674023e+09,'info','workspace','infra','Worktree ready at /legacy-data/worktrees/wf-1 on sf/wf-1 (base 9538aec9ec)','{}');
INSERT INTO "events" VALUES(14,1,1.797889875441429615e+09,'info','workspace','orchestrator','Step ''workspace'' succeeded on attempt 1 in 0.22s','{}');
INSERT INTO "events" VALUES(15,1,1.797889875464016199e+09,'info','reproduce','orchestrator','Step ''reproduce'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(16,1,1797889876.45424,'info','reproduce','qa','Reproduced: tests/test_issue_1.py fails on base; committed e753748922','{}');
INSERT INTO "events" VALUES(17,1,1.797889876479897261e+09,'info','reproduce','orchestrator','Step ''reproduce'' succeeded on attempt 1 in 1.00s','{}');
INSERT INTO "events" VALUES(18,1,1.797889876501346826e+09,'info','coding','orchestrator','Step ''coding'' started (role: coding, up to 3 attempts)','{}');
INSERT INTO "events" VALUES(19,1,1.797889876525366544e+09,'info','coding','orchestrator','Iteration 1 started','{"iteration": 1}');
INSERT INTO "events" VALUES(20,1,1.797889876589070559e+09,'info','coding','coding','Iteration 1, attempt 1: fresh implementation; repair tier 1 (focus, ops=[''compare'', ''bool'']) over [''shopcart/cart.py'']','{}');
INSERT INTO "events" VALUES(21,1,1.797889877451136827e+09,'info','coding','coding','Iteration 1: patch shopcart/cart.py line 36: `>` -> `>=`; committed a775f380d7 (fingerprint 6f9f00b306)','{}');
INSERT INTO "events" VALUES(22,1,1.797889877476547003e+09,'info','coding','orchestrator','Step ''coding'' succeeded on attempt 1 in 0.96s','{}');
INSERT INTO "events" VALUES(23,1,1.797889877498690128e+09,'info','testing','orchestrator','Step ''testing'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(24,1,1.79788987752270317e+09,'info',NULL,'orchestrator','Iteration 1: coding -> testing','{"iteration": 1, "to": "testing"}');
INSERT INTO "events" VALUES(25,1,1.797889878397289276e+09,'info','testing','qa','Iteration 1: repro=pass suite=pass probes=0/0 security=pass','{}');
INSERT INTO "events" VALUES(26,1,1.79788987843331027e+09,'info','testing','orchestrator','Step ''testing'' succeeded on attempt 1 in 0.92s','{}');
INSERT INTO "events" VALUES(27,1,1.79788987845501399e+09,'info','review','orchestrator','Step ''review'' started (role: review-panel, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(28,1,1.797889878479668379e+09,'info',NULL,'orchestrator','Iteration 1: testing -> reviewing','{"iteration": 1, "to": "reviewing"}');
INSERT INTO "events" VALUES(29,1,1.797889878621226549e+09,'info','review','review-panel','Iteration 1: 2 independent reviews — simulated-spec=approve, simulated-diff=approve. Diversity: SIMULATED: no real models; reviewers are independent by technique, not by model diversity','{}');
INSERT INTO "events" VALUES(30,1,1.797889878647740365e+09,'info','review','orchestrator','Step ''review'' succeeded on attempt 1 in 0.18s','{}');
INSERT INTO "events" VALUES(31,1,1.797889878676780224e+09,'info','feedback','orchestrator','Step ''feedback'' started (role: aggregator, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(32,1,1.797889878700891018e+09,'info',NULL,'orchestrator','Iteration 1: reviewing -> aggregating','{"iteration": 1, "to": "aggregating"}');
INSERT INTO "events" VALUES(33,1,1.797889878742159128e+09,'info',NULL,'orchestrator','Iteration 1: aggregating -> passed','{"iteration": 1, "to": "passed"}');
INSERT INTO "events" VALUES(34,1,1.797889878753782272e+09,'info','feedback','aggregator','Iteration 1 decision: pass — Iteration 1: no blocking findings and all deterministic checks are green.','{}');
INSERT INTO "events" VALUES(35,1,1.797889878781906367e+09,'info','feedback','orchestrator','Step ''feedback'' succeeded on attempt 1 in 0.09s','{}');
INSERT INTO "events" VALUES(36,1,1797889878.80543,'info','quality_gate','orchestrator','Step ''quality_gate'' started (role: quality-gate, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(37,1,1.797889879733317376e+09,'info','quality_gate','orchestrator','Step ''quality_gate'' succeeded on attempt 1 in 0.92s','{}');
INSERT INTO "events" VALUES(38,1,1.79788987975035119e+09,'info',NULL,'orchestrator','State running -> awaiting_approval: all automated checks done; waiting for a human decision','{"from": "running", "to": "awaiting_approval"}');
INSERT INTO "events" VALUES(39,2,1.797889879757506847e+09,'info',NULL,'orchestrator','State queued -> running: claimed by worker-23640-e0e216','{"from": "queued", "to": "running"}');
INSERT INTO "events" VALUES(40,2,1.797889879779597998e+09,'info','triage','orchestrator','Step ''triage'' started (role: triage, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(41,2,1.797889879828162908e+09,'info','triage','triage','Classified as bug (severity medium, confidence 1.0)','{"scores": {"bug": 5, "feature": 0, "support": 0}}');
INSERT INTO "events" VALUES(42,2,1.797889879853689432e+09,'info','triage','orchestrator','Step ''triage'' succeeded on attempt 1 in 0.06s','{}');
INSERT INTO "events" VALUES(43,2,1.797889879869206191e+09,'info',NULL,'orchestrator','Pipeline for bug: triage -> requirements -> plan -> workspace -> reproduce -> coding -> testing -> review -> feedback -> quality_gate -> approval','{}');
INSERT INTO "events" VALUES(44,2,1.797889879893621445e+09,'info','requirements','orchestrator','Step ''requirements'' started (role: requirements, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(45,2,1.797889879953968049e+09,'info','requirements','orchestrator','Step ''requirements'' succeeded on attempt 1 in 0.05s','{}');
INSERT INTO "events" VALUES(46,2,1.797889879976682902e+09,'info','plan','orchestrator','Step ''plan'' started (role: architecture, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(47,2,1.797889880026102782e+09,'info','plan','orchestrator','Step ''plan'' succeeded on attempt 1 in 0.04s','{}');
INSERT INTO "events" VALUES(48,2,1.797889880048183917e+09,'info','workspace','orchestrator','Step ''workspace'' started (role: infra, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(49,2,1.797889880262113809e+09,'info','workspace','infra','Worktree ready at /legacy-data/worktrees/wf-2 on sf/wf-2 (base 9538aec9ec)','{}');
INSERT INTO "events" VALUES(50,2,1.797889880289869309e+09,'info','workspace','orchestrator','Step ''workspace'' succeeded on attempt 1 in 0.22s','{}');
INSERT INTO "events" VALUES(51,2,1797889880.31282,'info','reproduce','orchestrator','Step ''reproduce'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(52,2,1.797889881349935055e+09,'info','reproduce','qa','Reproduced: tests/test_issue_2.py fails on base; committed e862d62d7d','{}');
INSERT INTO "events" VALUES(53,2,1.797889881376821041e+09,'info','reproduce','orchestrator','Step ''reproduce'' succeeded on attempt 1 in 1.05s','{}');
INSERT INTO "events" VALUES(54,2,1.79788988140116787e+09,'info','coding','orchestrator','Step ''coding'' started (role: coding, up to 3 attempts)','{}');
INSERT INTO "events" VALUES(55,2,1.797889881426434756e+09,'info','coding','orchestrator','Iteration 1 started','{"iteration": 1}');
INSERT INTO "events" VALUES(56,2,1.797889881489742756e+09,'info','coding','coding','Iteration 1, attempt 1: fresh implementation; repair tier 1 (focus, ops=[''compare'', ''bool'']) over [''shopcart/cart.py'']','{}');
INSERT INTO "events" VALUES(57,2,1.797889882241975785e+09,'info','coding','coding','Iteration 1: patch shopcart/cart.py line 59: `>` -> `>=`; committed 1c9b3d1690 (fingerprint 46f1a5a37c)','{}');
INSERT INTO "events" VALUES(58,2,1.797889882268782854e+09,'info','coding','orchestrator','Step ''coding'' succeeded on attempt 1 in 0.85s','{}');
INSERT INTO "events" VALUES(59,2,1.797889882292716742e+09,'info','testing','orchestrator','Step ''testing'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(60,2,1.797889882316006422e+09,'info',NULL,'orchestrator','Iteration 1: coding -> testing','{"iteration": 1, "to": "testing"}');
INSERT INTO "events" VALUES(61,2,1.797889883186122418e+09,'info','testing','qa','Iteration 1: repro=pass suite=pass probes=0/0 security=pass','{}');
INSERT INTO "events" VALUES(62,2,1.797889883212768077e+09,'info','testing','orchestrator','Step ''testing'' succeeded on attempt 1 in 0.91s','{}');
INSERT INTO "events" VALUES(63,2,1.79788988323515153e+09,'info','review','orchestrator','Step ''review'' started (role: review-panel, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(64,2,1.797889883259099245e+09,'info',NULL,'orchestrator','Iteration 1: testing -> reviewing','{"iteration": 1, "to": "reviewing"}');
INSERT INTO "events" VALUES(65,2,1.797889883698882341e+09,'info','review','review-panel','Iteration 1: 2 independent reviews — simulated-spec=request_changes, simulated-diff=approve. Diversity: SIMULATED: no real models; reviewers are independent by technique, not by model diversity','{}');
INSERT INTO "events" VALUES(66,2,1.797889883725653172e+09,'info','review','orchestrator','Step ''review'' succeeded on attempt 1 in 0.48s','{}');
INSERT INTO "events" VALUES(67,2,1.797889883748657941e+09,'info','feedback','orchestrator','Step ''feedback'' started (role: aggregator, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(68,2,1.797889883773798227e+09,'info',NULL,'orchestrator','Iteration 1: reviewing -> aggregating','{"iteration": 1, "to": "aggregating"}');
INSERT INTO "events" VALUES(69,2,1.797889883912843943e+09,'info',NULL,'orchestrator','Iteration 1: aggregating -> revise','{"iteration": 1, "to": "revise"}');
INSERT INTO "events" VALUES(70,2,1.79788988392685604e+09,'info','feedback','aggregator','Iteration 1 decision: revise — Iteration 1: 1 blocking finding(s); sending feedback to the coding agent.','{}');
INSERT INTO "events" VALUES(71,2,1.797889883954658509e+09,'info','feedback','orchestrator','Step ''feedback'' succeeded on attempt 1 in 0.19s','{}');
INSERT INTO "events" VALUES(72,2,1.797889883991627694e+09,'info','feedback','orchestrator','Revision requested: iteration 1 -> 2; 1 feedback item(s) passed to the coding agent','{}');
INSERT INTO "events" VALUES(73,2,1.797889884014595747e+09,'info','coding','orchestrator','Step ''coding'' started (role: coding, up to 3 attempts)','{}');
INSERT INTO "events" VALUES(74,2,1.797889884038957834e+09,'info','coding','orchestrator','Iteration 2 started','{"iteration": 2}');
INSERT INTO "events" VALUES(75,2,1.797889884101670742e+09,'info','coding','coding','Iteration 2, attempt 1: revision of iteration 1 (build_on_previous) with 1 feedback item(s), 1 required probe(s), 1 rejected solution(s) excluded; repair tier 1 (focus, ops=[''compare'', ''bool'']) over [''shopcart/cart.py'']','{}');
INSERT INTO "events" VALUES(76,2,1.797889884851872445e+09,'info','coding','coding','Iteration 2: patch shopcart/cart.py line 57: `>` -> `>=`; committed cff89adaac (fingerprint 36826813d6)','{}');
INSERT INTO "events" VALUES(77,2,1.797889884878201247e+09,'info','coding','orchestrator','Step ''coding'' succeeded on attempt 1 in 0.85s','{}');
INSERT INTO "events" VALUES(78,2,1.797889884900437593e+09,'info','testing','orchestrator','Step ''testing'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(79,2,1.79788988492495346e+09,'info',NULL,'orchestrator','Iteration 2: coding -> testing','{"iteration": 2, "to": "testing"}');
INSERT INTO "events" VALUES(80,2,1797889885.89478,'info','testing','qa','Iteration 2: repro=pass suite=pass probes=1/1 security=pass','{}');
INSERT INTO "events" VALUES(81,2,1.797889885922937393e+09,'info','testing','orchestrator','Step ''testing'' succeeded on attempt 1 in 1.01s','{}');
INSERT INTO "events" VALUES(82,2,1.797889885949041129e+09,'info','review','orchestrator','Step ''review'' started (role: review-panel, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(83,2,1.797889885975815773e+09,'info',NULL,'orchestrator','Iteration 2: testing -> reviewing','{"iteration": 2, "to": "reviewing"}');
INSERT INTO "events" VALUES(84,2,1.797889886501458407e+09,'info','review','review-panel','Iteration 2: 2 independent reviews — simulated-spec=approve, simulated-diff=approve. Diversity: SIMULATED: no real models; reviewers are independent by technique, not by model diversity','{}');
INSERT INTO "events" VALUES(85,2,1.797889886528699159e+09,'info','review','orchestrator','Step ''review'' succeeded on attempt 1 in 0.56s','{}');
INSERT INTO "events" VALUES(86,2,1.79788988655114293e+09,'info','feedback','orchestrator','Step ''feedback'' started (role: aggregator, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(87,2,1.797889886575453281e+09,'info',NULL,'orchestrator','Iteration 2: reviewing -> aggregating','{"iteration": 2, "to": "aggregating"}');
INSERT INTO "events" VALUES(88,2,1.797889886614502429e+09,'info',NULL,'orchestrator','Iteration 2: aggregating -> passed','{"iteration": 2, "to": "passed"}');
INSERT INTO "events" VALUES(89,2,1.797889886627573251e+09,'info','feedback','aggregator','Iteration 2 decision: pass — Iteration 2: no blocking findings and all deterministic checks are green.','{}');
INSERT INTO "events" VALUES(90,2,1.79788988665365553e+09,'info','feedback','orchestrator','Step ''feedback'' succeeded on attempt 1 in 0.09s','{}');
INSERT INTO "events" VALUES(91,2,1.79788988668705821e+09,'info','quality_gate','orchestrator','Step ''quality_gate'' started (role: quality-gate, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(92,2,1.797889887710763693e+09,'info','quality_gate','orchestrator','Step ''quality_gate'' succeeded on attempt 1 in 1.01s','{}');
INSERT INTO "events" VALUES(93,2,1.797889887726720571e+09,'info',NULL,'orchestrator','State running -> awaiting_approval: all automated checks done; waiting for a human decision','{"from": "running", "to": "awaiting_approval"}');
INSERT INTO "events" VALUES(94,1,1.797889887736874341e+09,'info',NULL,'human:legacy-approver','State awaiting_approval -> approved: looks right','{"from": "awaiting_approval", "to": "approved"}');
INSERT INTO "events" VALUES(95,1,1.79788988775766921e+09,'info',NULL,'orchestrator','Branch sf/wf-1 is ready for a human to merge. System Factory does not merge, push or deploy.','{}');
INSERT INTO "events" VALUES(96,3,1.797889887764869689e+09,'info',NULL,'intake','Issue #3 received from sample:shipping: Free shipping not applied for orders of exactly $50','{}');
INSERT INTO "events" VALUES(97,3,1.797889887825509072e+09,'info',NULL,'human:legacy-human','Cancellation requested by legacy-human','{}');
INSERT INTO "events" VALUES(98,3,1.797889887842017174e+09,'info',NULL,'human:legacy-human','State queued -> cancelled: cancelled by request','{"from": "queued", "to": "cancelled"}');
INSERT INTO "events" VALUES(99,4,1.797889887848770618e+09,'info',NULL,'intake','Issue #4 received from sample:bulk: Bulk discount not applied when ordering exactly 10 units','{}');
INSERT INTO "events" VALUES(100,4,1.797889887904645204e+09,'info',NULL,'orchestrator','State queued -> running: claimed by worker-23640-f9800b','{"from": "queued", "to": "running"}');
INSERT INTO "events" VALUES(101,4,1.797889887925997735e+09,'info','triage','orchestrator','Step ''triage'' started (role: triage, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(102,4,1.797889887975220204e+09,'info','triage','triage','Classified as bug (severity medium, confidence 1.0)','{"scores": {"bug": 5, "feature": 0, "support": 0}}');
INSERT INTO "events" VALUES(103,4,1.797889888002521277e+09,'info','triage','orchestrator','Step ''triage'' succeeded on attempt 1 in 0.06s','{}');
INSERT INTO "events" VALUES(104,4,1.797889888017799855e+09,'info',NULL,'orchestrator','Pipeline for bug: triage -> requirements -> plan -> workspace -> reproduce -> coding -> testing -> review -> feedback -> quality_gate -> approval','{}');
INSERT INTO "events" VALUES(105,4,1.797889888040193319e+09,'info','requirements','orchestrator','Step ''requirements'' started (role: requirements, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(106,4,1.797889888090227604e+09,'info','requirements','orchestrator','Step ''requirements'' succeeded on attempt 1 in 0.04s','{}');
INSERT INTO "events" VALUES(107,4,1.797889888113124848e+09,'info','plan','orchestrator','Step ''plan'' started (role: architecture, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(108,4,1.797889888162663221e+09,'info','plan','orchestrator','Step ''plan'' succeeded on attempt 1 in 0.03s','{}');
INSERT INTO "events" VALUES(109,4,1.797889888184876918e+09,'info','workspace','orchestrator','Step ''workspace'' started (role: infra, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(110,4,1.79788988839229083e+09,'info','workspace','infra','Worktree ready at /legacy-data/worktrees/wf-4 on sf/wf-4 (base 9538aec9ec)','{}');
INSERT INTO "events" VALUES(111,4,1.797889888418790818e+09,'info','workspace','orchestrator','Step ''workspace'' succeeded on attempt 1 in 0.22s','{}');
INSERT INTO "events" VALUES(112,4,1.797889888452589274e+09,'info','reproduce','orchestrator','Step ''reproduce'' started (role: qa, up to 2 attempts)','{}');
INSERT INTO "events" VALUES(113,4,1.79788988848063445e+09,'warning','reproduce','orchestrator','Attempt 1 failed (retryable): INJECTED transient fault on attempt 1 (demo fault injection)','{}');
INSERT INTO "events" VALUES(114,4,1.79788988874620843e+09,'info','reproduce','orchestrator','Retrying ''reproduce'' (attempt 2)','{}');
INSERT INTO "events" VALUES(115,4,1.797889888775042296e+09,'warning','reproduce','orchestrator','Attempt 2 failed (retryable): INJECTED transient fault on attempt 2 (demo fault injection)','{}');
INSERT INTO "events" VALUES(116,4,1.797889888792236804e+09,'info',NULL,'orchestrator','State running -> failed: reproduce: retries exhausted after 2 attempts; last error: INJECTED transient fault on attempt 2 (demo fault injection)','{"from": "running", "to": "failed"}');
INSERT INTO "events" VALUES(117,5,1.797889888810623169e+09,'info',NULL,'intake','Issue #5 received from sample:shipping: Free shipping not applied for orders of exactly $50','{}');
INSERT INTO "events" VALUES(118,5,1.797889888864374876e+09,'info',NULL,'orchestrator','State queued -> running: claimed by worker-legacy-crashed','{"from": "queued", "to": "running"}');
CREATE TABLE evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    step TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
INSERT INTO "evidence" VALUES(1,1,'requirements','prd','Product requirements (PRD)','# Free shipping not applied for orders of exactly $50
Type: bug

## Problem
Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.

## Expected behaviour
- `cart.shipping()` -> `0.0`

## Acceptance criteria
- A reproduction test derived from the issue example fails on the base commit
- The same test passes after the change
- The full existing test suite still passes
- Only the source files named in the plan are modified; tests are not modified by the coding agent
- No security findings of high severity in the diff
- A human approves the change before it is merged (System Factory never merges)','{}',1.797889875088034868e+09);
INSERT INTO "evidence" VALUES(2,1,'plan','plan','Implementation plan','1. Create isolated git worktree on branch sf/wf-1
2. Run baseline test suite on base commit
3. Generate reproduction test from issue example; confirm it fails; commit it
4. Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)
5. Re-run reproduction test and full suite; capture evidence
6. Security scan + review of the fix diff
7. Stop and wait for human approval (no merge, no deploy)','{}',1.797889875158607721e+09);
INSERT INTO "evidence" VALUES(3,1,'reproduce','test_run','Baseline suite on base commit','.................                                                        [100%]
17 passed in 0.02s
','{"exit_code": 0, "summary": "17 passed in 0.02s", "commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}',1.797889875931480884e+09);
INSERT INTO "evidence" VALUES(4,1,'reproduce','test_run','Reproduction test on base commit (expected to FAIL)','F                                                                        [100%]
================================== FAILURES ===================================
__________________________ test_issue_1_reproduction __________________________

    def test_issue_1_reproduction():
        result, output = run_example()
>       assert result.failed == 0, output
E       AssertionError: **********************************************************************
E         File "issue #1", line 4, in issue_1
E         Failed example:
E             cart.shipping()
E         Expected:
E             0.0
E         Got:
E             4.99
E         
E       assert 1 == 0
E        +  where 1 = TestResults(failed=1, attempted=4).failed

tests\test_issue_1.py:23: AssertionError
=========================== short test summary info ===========================
FAILED tests/test_issue_1.py::test_issue_1_reproduction - AssertionError: ***...
1 failed in 0.04s
','{"exit_code": 1, "summary": "1 failed in 0.04s", "commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e", "expected": "fail"}',1.797889876338156701e+09);
INSERT INTO "evidence" VALUES(5,1,'coding','repair_search','Iteration 1 attempt 1: tier 1 search, 3 candidates','shopcart/cart.py line 24: `<=` -> `<`: repro=fail feedback=- suite=-
shopcart/cart.py line 26: `<` -> `<=`: repro=fail feedback=- suite=-
shopcart/cart.py line 36: `>` -> `>=`: repro=pass feedback=- suite=pass','{"tier": 1, "found": true, "iteration": 1, "localisation": {"scope": "focus", "operators": ["compare", "bool"], "identifiers": ["Cart", "add", "cart", "shipping"], "files": ["shopcart/cart.py"], "skipped_rejected": 0, "ranges": {"shopcart/cart.py": [[23, 28], [33, 38]]}}}',1.797889877297060252e+09);
INSERT INTO "evidence" VALUES(6,1,'coding','patch','Iteration 1 patch (cumulative vs. repro commit)','diff --git a/shopcart/cart.py b/shopcart/cart.py
index 347ae02..42d2f5f 100644
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -33,7 +33,7 @@ class Cart:
     def shipping(self) -> float:
         if not self.items:
             return 0.0
-        if self.subtotal() > FREE_SHIPPING_THRESHOLD:
+        if self.subtotal() >= FREE_SHIPPING_THRESHOLD:
             return 0.0
         return FLAT_SHIPPING','{"iteration": 1, "file": "shopcart/cart.py", "mutation": "line 36: `>` -> `>=`", "fingerprint": "6f9f00b3064a349c"}',1.797889877444626093e+09);
INSERT INTO "evidence" VALUES(7,1,'testing','test_run','Iteration 1: reproduction test (expected to PASS)','.                                                                        [100%]
1 passed in 0.01s
','{"exit_code": 0, "summary": "1 passed in 0.01s", "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "iteration": 1}',1.797889877944082498e+09);
INSERT INTO "evidence" VALUES(8,1,'testing','test_run','Iteration 1: full regression suite','..................                                                       [100%]
18 passed in 0.02s
','{"exit_code": 0, "summary": "18 passed in 0.02s", "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "iteration": 1}',1.797889878325373412e+09);
INSERT INTO "evidence" VALUES(9,1,'review','review','Iteration 1: reviewer simulated-spec — approve','simulated / spec-conformance-v1 (SIMULATED) — technique: executes docstring examples of every function the patch modifies
verdict: approve
Checked 0 documented example(s) of modified functions; 0 finding(s).

','{"iteration": 1, "verdict": "approve", "simulated": true}',1.797889878597193957e+09);
INSERT INTO "evidence" VALUES(10,1,'review','review','Iteration 1: reviewer simulated-diff — approve','simulated / diff-heuristics-v1 (SIMULATED) — technique: diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback
verdict: approve
Reviewed 1 hunk(s), 2 changed line(s); 0 finding(s).

','{"iteration": 1, "verdict": "approve", "simulated": true}',1.797889878613715649e+09);
INSERT INTO "evidence" VALUES(11,1,'feedback','feedback','Iteration 1: aggregated feedback — pass','Iteration 1 — decision: PASS
Iteration 1: no blocking findings and all deterministic checks are green.

No findings.

Revision strategy for next attempt: build_on_previous','{"iteration": 1, "decision": "pass", "blocking": 0}',1.797889878748274327e+09);
INSERT INTO "evidence" VALUES(12,1,'quality_gate','diff','Final diff 9538aec9ec..a775f380d7 (test + fix)','diff --git a/shopcart/cart.py b/shopcart/cart.py
index 347ae02..42d2f5f 100644
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -33,7 +33,7 @@ class Cart:
     def shipping(self) -> float:
         if not self.items:
             return 0.0
-        if self.subtotal() > FREE_SHIPPING_THRESHOLD:
+        if self.subtotal() >= FREE_SHIPPING_THRESHOLD:
             return 0.0
         return FLAT_SHIPPING
 
diff --git a/tests/test_issue_1.py b/tests/test_issue_1.py
new file mode 100644
index 0000000..eabdc23
--- /dev/null
+++ b/tests/test_issue_1.py
@@ -0,0 +1,29 @@
+"""Reproduction test for issue #1: Free shipping not applied for orders of exactly $50
+
+Generated by System Factory (QA role) from the example in the issue report.
+It must FAIL on the base commit and PASS after the fix.
+"""
+import doctest
+import sys
+
+EXAMPLE = ''>>> from shopcart.cart import Cart\n>>> cart = Cart()\n>>> cart.add("mug", 25.0, quantity=2)\n>>> cart.shipping()\n0.0\n''
+
+
+def run_example():
+    parser = doctest.DocTestParser()
+    test = parser.get_doctest(EXAMPLE, {}, "issue_1", "issue #1", 0)
+    runner = doctest.DocTestRunner(optionflags=doctest.NORMALIZE_WHITESPACE | doctest.ELLIPSIS)
+    output = []
+    result = runner.run(test, out=output.append)
+    return result, "".join(output)
+
+
+def test_issue_1_reproduction():
+    result, output = run_example()
+    assert result.failed == 0, output
+
+
+if __name__ == "__main__":
+    result, output = run_example()
+    print(output or "ok")
+    sys.exit(1 if result.failed else 0)','{}',1.797889879697291374e+09);
INSERT INTO "evidence" VALUES(13,1,'quality_gate','quality_gate','Quality gate — SUCCESS','Checks:
[PASS] repro_fails_on_base: reproduction test failed on the base commit
[PASS] repro_passes: reproduction test re-run on a775f380d7: 1 passed in 0.01s
[PASS] suite_passes: full suite re-run: 18 passed in 0.02s
[PASS] review_probes: 0/0 probes from review feedback pass
[PASS] scope: changed files: shopcart/cart.py
[PASS] security: 0 scanner finding(s), none high
[PASS] loop_passed: final iteration 1 decision: pass
[PASS] no_blocking_findings: 0 unresolved blocking finding(s) after evidence confirmation
[PASS] independent_reviews: 2 independent reviews completed in the final iteration
[PASS] reviews_inspected_change: 2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)
[PASS] no_unresolved_evidence: 0 finding(s) with unsupported or conflicting evidence
[PASS] reviewed_commit_is_final: reviewed commit a775f380d7 vs final HEAD a775f380d7, worktree clean
[PASS] budget: 1/4 iterations, $0.0000 of $1.00

Acceptance criteria:
[PASS] A reproduction test derived from the issue example fails on the base commit — reproduction test failed on the base commit
[PASS] The same test passes after the change — reproduction test re-run on a775f380d7: 1 passed in 0.01s
[PASS] The full existing test suite still passes — full suite re-run: 18 passed in 0.02s
[PASS] Only the source files named in the plan are modified; tests are not modified by the coding agent — changed files: shopcart/cart.py
[PASS] No security findings of high severity in the diff — 0 scanner finding(s), none high
[PASS] A human approves the change before it is merged (System Factory never merges) — enforced by the approval gate

Quality gate: SUCCESS. Final decision belongs to a human approver; nothing is merged.','{"status": "SUCCESS"}',1.797889879706798316e+09);
INSERT INTO "evidence" VALUES(14,2,'requirements','prd','Product requirements (PRD)','# Bulk discount not applied when ordering exactly 10 units
Type: bug

## Problem
The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.

## Expected behaviour
- `bulk_discount_percent(10)` -> `5.0`

## Acceptance criteria
- A reproduction test derived from the issue example fails on the base commit
- The same test passes after the change
- The full existing test suite still passes
- Only the source files named in the plan are modified; tests are not modified by the coding agent
- No security findings of high severity in the diff
- A human approves the change before it is merged (System Factory never merges)','{}',1.797889879915933133e+09);
INSERT INTO "evidence" VALUES(15,2,'plan','plan','Implementation plan','1. Create isolated git worktree on branch sf/wf-2
2. Run baseline test suite on base commit
3. Generate reproduction test from issue example; confirm it fails; commit it
4. Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)
5. Re-run reproduction test and full suite; capture evidence
6. Security scan + review of the fix diff
7. Stop and wait for human approval (no merge, no deploy)','{}',1.797889879998999595e+09);
INSERT INTO "evidence" VALUES(16,2,'reproduce','test_run','Baseline suite on base commit','.................                                                        [100%]
17 passed in 0.02s
','{"exit_code": 0, "summary": "17 passed in 0.02s", "commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}',1.797889880833818197e+09);
INSERT INTO "evidence" VALUES(17,2,'reproduce','test_run','Reproduction test on base commit (expected to FAIL)','F                                                                        [100%]
================================== FAILURES ===================================
__________________________ test_issue_2_reproduction __________________________

    def test_issue_2_reproduction():
        result, output = run_example()
>       assert result.failed == 0, output
E       AssertionError: **********************************************************************
E         File "issue #2", line 2, in issue_2
E         Failed example:
E             bulk_discount_percent(10)
E         Expected:
E             5.0
E         Got:
E             0.0
E         
E       assert 1 == 0
E        +  where 1 = TestResults(failed=1, attempted=2).failed

tests\test_issue_2.py:23: AssertionError
=========================== short test summary info ===========================
FAILED tests/test_issue_2.py::test_issue_2_reproduction - AssertionError: ***...
1 failed in 0.04s
','{"exit_code": 1, "summary": "1 failed in 0.04s", "commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e", "expected": "fail"}',1.797889881234813691e+09);
INSERT INTO "evidence" VALUES(18,2,'coding','repair_search','Iteration 1 attempt 1: tier 1 search, 2 candidates','shopcart/cart.py line 57: `>` -> `>=`: repro=fail feedback=- suite=-
shopcart/cart.py line 59: `>` -> `>=`: repro=pass feedback=- suite=pass','{"tier": 1, "found": true, "iteration": 1, "localisation": {"scope": "focus", "operators": ["compare", "bool"], "identifiers": ["bulk_discount_percent"], "files": ["shopcart/cart.py"], "skipped_rejected": 0, "ranges": {"shopcart/cart.py": [[47, 61]]}}}',1.797889882092566968e+09);
INSERT INTO "evidence" VALUES(19,2,'coding','patch','Iteration 1 patch (cumulative vs. repro commit)','diff --git a/shopcart/cart.py b/shopcart/cart.py
index 347ae02..87dfa89 100644
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -56,7 +56,7 @@ def bulk_discount_percent(quantity: int) -> float:
     """
     if quantity > 50:
         return 10.0
-    if quantity > 10:
+    if quantity >= 10:
         return 5.0
     return 0.0','{"iteration": 1, "file": "shopcart/cart.py", "mutation": "line 59: `>` -> `>=`", "fingerprint": "46f1a5a37cfcd72f"}',1.797889882235977889e+09);
INSERT INTO "evidence" VALUES(20,2,'testing','test_run','Iteration 1: reproduction test (expected to PASS)','.                                                                        [100%]
1 passed in 0.01s
','{"exit_code": 0, "summary": "1 passed in 0.01s", "commit": "1c9b3d169022473986a67357c04d7e5e47522327", "iteration": 1}',1.797889882733133316e+09);
INSERT INTO "evidence" VALUES(21,2,'testing','test_run','Iteration 1: full regression suite','..................                                                       [100%]
18 passed in 0.02s
','{"exit_code": 0, "summary": "18 passed in 0.02s", "commit": "1c9b3d169022473986a67357c04d7e5e47522327", "iteration": 1}',1.797889883119353533e+09);
INSERT INTO "evidence" VALUES(22,2,'review','review','Iteration 1: reviewer simulated-spec — request_changes','simulated / spec-conformance-v1 (SIMULATED) — technique: executes docstring examples of every function the patch modifies
verdict: request_changes
Checked 3 documented example(s) of modified functions; 1 finding(s).

[blocking] Documented example fails for modified function `bulk_discount_percent`
    `bulk_discount_percent(50)` is documented to return `10.0` but returns `5.0` after the patch.','{"iteration": 1, "verdict": "request_changes", "simulated": true}',1.797889883676573276e+09);
INSERT INTO "evidence" VALUES(23,2,'review','review','Iteration 1: reviewer simulated-diff — approve','simulated / diff-heuristics-v1 (SIMULATED) — technique: diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback
verdict: approve
Reviewed 1 hunk(s), 2 changed line(s); 1 finding(s).

[major] Same `>` boundary pattern left unchanged at line 57
    The patch changed `>` to `>=` at line 59 but `if quantity > 50:` in the same function still uses `>`.','{"iteration": 1, "verdict": "approve", "simulated": true}',1.797889883691376447e+09);
INSERT INTO "evidence" VALUES(24,2,'feedback','feedback','Iteration 1: aggregated feedback — revise','Iteration 1 — decision: REVISE
Iteration 1: 1 blocking finding(s); sending feedback to the coding agent.

[F1] [BLOCKING] shopcart/cart.py::bulk_discount_percent — Documented example fails for modified function `bulk_discount_percent`
     sources: simulated-diff, simulated-spec  (corroborated)
     - simulated-spec: [blocking] Documented example fails for modified function `bulk_discount_percent` (confirmed by re-execution)
       `bulk_discount_percent(50)` is documented to return `10.0` but returns `5.0` after the patch.
     - simulated-diff: [major] Same `>` boundary pattern left unchanged at line 57
       The patch changed `>` to `>=` at line 59 but `if quantity > 50:` in the same function still uses `>`.
     suggestion: Make `bulk_discount_percent` satisfy every documented example, not only the reported one.
     suggestion: Check whether line 57 needs the same `>` -> `>=` change.
     required probe:
       >>> from shopcart.cart import bulk_discount_percent
       >>> bulk_discount_percent(50)
       10.0

Revision strategy for next attempt: build_on_previous','{"iteration": 1, "decision": "revise", "blocking": 1}',1.797889883919349194e+09);
INSERT INTO "evidence" VALUES(25,2,'coding','repair_search','Iteration 2 attempt 1: tier 1 search, 1 candidates','shopcart/cart.py line 57: `>` -> `>=`: repro=pass feedback=pass suite=pass','{"tier": 1, "found": true, "iteration": 2, "localisation": {"scope": "focus", "operators": ["compare", "bool"], "identifiers": ["bulk_discount_percent"], "files": ["shopcart/cart.py"], "skipped_rejected": 0, "ranges": {"shopcart/cart.py": [[47, 47], [57, 57], [47, 61]]}}}',1.797889884699787855e+09);
INSERT INTO "evidence" VALUES(26,2,'coding','patch','Iteration 2 patch (cumulative vs. repro commit)','diff --git a/shopcart/cart.py b/shopcart/cart.py
index 347ae02..ed5d52f 100644
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -54,9 +54,9 @@ def bulk_discount_percent(quantity: int) -> float:
     >>> bulk_discount_percent(50)
     10.0
     """
-    if quantity > 50:
+    if quantity >= 50:
         return 10.0
-    if quantity > 10:
+    if quantity >= 10:
         return 5.0
     return 0.0','{"iteration": 2, "file": "shopcart/cart.py", "mutation": "line 57: `>` -> `>=`", "fingerprint": "36826813d632e6b0"}',1.797889884841211319e+09);
INSERT INTO "evidence" VALUES(27,2,'testing','test_run','Iteration 2: reproduction test (expected to PASS)','.                                                                        [100%]
1 passed in 0.01s
','{"exit_code": 0, "summary": "1 passed in 0.01s", "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "iteration": 2}',1.797889885340573787e+09);
INSERT INTO "evidence" VALUES(28,2,'testing','test_run','Iteration 2: full regression suite','..................                                                       [100%]
18 passed in 0.02s
','{"exit_code": 0, "summary": "18 passed in 0.02s", "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "iteration": 2}',1.79788988572042203e+09);
INSERT INTO "evidence" VALUES(29,2,'testing','test_run','Iteration 2: probes from earlier review feedback','P-d828a288: PASS
>>> from shopcart.cart import bulk_discount_percent
>>> bulk_discount_percent(50)
10.0
','{"iteration": 2, "passed": true}',1.797889885828737021e+09);
INSERT INTO "evidence" VALUES(30,2,'review','review','Iteration 2: reviewer simulated-spec — approve','simulated / spec-conformance-v1 (SIMULATED) — technique: executes docstring examples of every function the patch modifies
verdict: approve
Checked 3 documented example(s) of modified functions; 0 finding(s).

','{"iteration": 2, "verdict": "approve", "simulated": true}',1.79788988647868228e+09);
INSERT INTO "evidence" VALUES(31,2,'review','review','Iteration 2: reviewer simulated-diff — approve','simulated / diff-heuristics-v1 (SIMULATED) — technique: diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback
verdict: approve
Reviewed 2 hunk(s), 4 changed line(s); 0 finding(s).

','{"iteration": 2, "verdict": "approve", "simulated": true}',1.797889886494950295e+09);
INSERT INTO "evidence" VALUES(32,2,'feedback','feedback','Iteration 2: aggregated feedback — pass','Iteration 2 — decision: PASS
Iteration 2: no blocking findings and all deterministic checks are green.

No findings.

Revision strategy for next attempt: build_on_previous','{"iteration": 2, "decision": "pass", "blocking": 0}',1.797889886620561123e+09);
INSERT INTO "evidence" VALUES(33,2,'quality_gate','diff','Final diff 9538aec9ec..cff89adaac (test + fix)','diff --git a/shopcart/cart.py b/shopcart/cart.py
index 347ae02..ed5d52f 100644
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -54,9 +54,9 @@ def bulk_discount_percent(quantity: int) -> float:
     >>> bulk_discount_percent(50)
     10.0
     """
-    if quantity > 50:
+    if quantity >= 50:
         return 10.0
-    if quantity > 10:
+    if quantity >= 10:
         return 5.0
     return 0.0
 
diff --git a/tests/test_issue_2.py b/tests/test_issue_2.py
new file mode 100644
index 0000000..898daca
--- /dev/null
+++ b/tests/test_issue_2.py
@@ -0,0 +1,29 @@
+"""Reproduction test for issue #2: Bulk discount not applied when ordering exactly 10 units
+
+Generated by System Factory (QA role) from the example in the issue report.
+It must FAIL on the base commit and PASS after the fix.
+"""
+import doctest
+import sys
+
+EXAMPLE = ''>>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(10)\n5.0\n''
+
+
+def run_example():
+    parser = doctest.DocTestParser()
+    test = parser.get_doctest(EXAMPLE, {}, "issue_2", "issue #2", 0)
+    runner = doctest.DocTestRunner(optionflags=doctest.NORMALIZE_WHITESPACE | doctest.ELLIPSIS)
+    output = []
+    result = runner.run(test, out=output.append)
+    return result, "".join(output)
+
+
+def test_issue_2_reproduction():
+    result, output = run_example()
+    assert result.failed == 0, output
+
+
+if __name__ == "__main__":
+    result, output = run_example()
+    print(output or "ok")
+    sys.exit(1 if result.failed else 0)','{}',1.797889887676563739e+09);
INSERT INTO "evidence" VALUES(34,2,'quality_gate','quality_gate','Quality gate — SUCCESS','Checks:
[PASS] repro_fails_on_base: reproduction test failed on the base commit
[PASS] repro_passes: reproduction test re-run on cff89adaac: 1 passed in 0.01s
[PASS] suite_passes: full suite re-run: 18 passed in 0.02s
[PASS] review_probes: 1/1 probes from review feedback pass
[PASS] scope: changed files: shopcart/cart.py
[PASS] security: 0 scanner finding(s), none high
[PASS] loop_passed: final iteration 2 decision: pass
[PASS] no_blocking_findings: 0 unresolved blocking finding(s) after evidence confirmation
[PASS] independent_reviews: 2 independent reviews completed in the final iteration
[PASS] reviews_inspected_change: 2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)
[PASS] no_unresolved_evidence: 0 finding(s) with unsupported or conflicting evidence
[PASS] reviewed_commit_is_final: reviewed commit cff89adaac vs final HEAD cff89adaac, worktree clean
[PASS] budget: 2/4 iterations, $0.0000 of $1.00

Acceptance criteria:
[PASS] A reproduction test derived from the issue example fails on the base commit — reproduction test failed on the base commit
[PASS] The same test passes after the change — reproduction test re-run on cff89adaac: 1 passed in 0.01s
[PASS] The full existing test suite still passes — full suite re-run: 18 passed in 0.02s
[PASS] Only the source files named in the plan are modified; tests are not modified by the coding agent — changed files: shopcart/cart.py
[PASS] No security findings of high severity in the diff — 0 scanner finding(s), none high
[PASS] A human approves the change before it is merged (System Factory never merges) — enforced by the approval gate

Quality gate: SUCCESS. Final decision belongs to a human approver; nothing is merged.','{"status": "SUCCESS"}',1.797889887682560921e+09);
INSERT INTO "evidence" VALUES(35,4,'requirements','prd','Product requirements (PRD)','# Bulk discount not applied when ordering exactly 10 units
Type: bug

## Problem
The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.

## Expected behaviour
- `bulk_discount_percent(10)` -> `5.0`

## Acceptance criteria
- A reproduction test derived from the issue example fails on the base commit
- The same test passes after the change
- The full existing test suite still passes
- Only the source files named in the plan are modified; tests are not modified by the coding agent
- No security findings of high severity in the diff
- A human approves the change before it is merged (System Factory never merges)','{}',1.797889888062954426e+09);
INSERT INTO "evidence" VALUES(36,4,'plan','plan','Implementation plan','1. Create isolated git worktree on branch sf/wf-4
2. Run baseline test suite on base commit
3. Generate reproduction test from issue example; confirm it fails; commit it
4. Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)
5. Re-run reproduction test and full suite; capture evidence
6. Security scan + review of the fix diff
7. Stop and wait for human approval (no merge, no deploy)','{}',1.797889888136696338e+09);
CREATE TABLE issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at REAL NOT NULL
);
INSERT INTO "issues" VALUES(1,'Free shipping not applied for orders of exactly $50','Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.

```python
>>> from shopcart.cart import Cart
>>> cart = Cart()
>>> cart.add("mug", 25.0, quantity=2)
>>> cart.shipping()
0.0
```
','sample:shipping',1.797889874818164587e+09);
INSERT INTO "issues" VALUES(2,'Bulk discount not applied when ordering exactly 10 units','The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.

```python
>>> from shopcart.cart import bulk_discount_percent
>>> bulk_discount_percent(10)
5.0
```
','sample:bulk',1.797889874874410153e+09);
INSERT INTO "issues" VALUES(3,'Free shipping not applied for orders of exactly $50','Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.

```python
>>> from shopcart.cart import Cart
>>> cart = Cart()
>>> cart.add("mug", 25.0, quantity=2)
>>> cart.shipping()
0.0
```
','sample:shipping',1.797889887763847113e+09);
INSERT INTO "issues" VALUES(4,'Bulk discount not applied when ordering exactly 10 units','The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.

```python
>>> from shopcart.cart import bulk_discount_percent
>>> bulk_discount_percent(10)
5.0
```
','sample:bulk',1.797889887847727299e+09);
INSERT INTO "issues" VALUES(5,'Free shipping not applied for orders of exactly $50','Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.

```python
>>> from shopcart.cart import Cart
>>> cart = Cart()
>>> cart.add("mug", 25.0, quantity=2)
>>> cart.shipping()
0.0
```
','sample:shipping',1.797889888809627295e+09);
CREATE TABLE iterations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    n INTEGER NOT NULL,
    status TEXT NOT NULL,
    base TEXT,
    "commit" TEXT,
    fingerprint TEXT,
    patch TEXT NOT NULL DEFAULT '{}',
    tests TEXT NOT NULL DEFAULT '{}',
    feedback TEXT NOT NULL DEFAULT '{}',
    failure_signature TEXT,
    blocking_count INTEGER,
    decision TEXT,
    decision_reason TEXT,
    started_at REAL NOT NULL,
    finished_at REAL,
    UNIQUE(workflow_id, n)
);
INSERT INTO "iterations" VALUES(1,1,1,'passed','e753748922a673b7a1e2eb9bfb863fe38f76563b','a775f380d734bc264416d3f8dc7c04acf0dcf10c','6f9f00b3064a349c','{"file": "shopcart/cart.py", "mutation": "line 36: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "fresh", "base": "e753748922a673b7a1e2eb9bfb863fe38f76563b", "addressed": [], "required_probes": 0, "candidates_evaluated": 3, "skipped_rejected": 0}','{"iteration": 1, "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 1, "lines_removed": 1, "scanner": "static pattern + scope rules v1"}, "all_passed": true}','{"items": [], "blocking_count": 0, "unresolved_count": 0, "signature": null, "checks": [], "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "strategy": "build_on_previous", "probes": [], "focus": {"lines": {}, "functions": []}}',NULL,0,'pass','Iteration 1: no blocking findings and all deterministic checks are green.',1.797889876525366544e+09,1.797889878742159128e+09);
INSERT INTO "iterations" VALUES(2,2,1,'revise','e862d62d7ddcf679bc91263ff1f915800661012a','1c9b3d169022473986a67357c04d7e5e47522327','46f1a5a37cfcd72f','{"file": "shopcart/cart.py", "mutation": "line 59: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "fresh", "base": "e862d62d7ddcf679bc91263ff1f915800661012a", "addressed": [], "required_probes": 0, "candidates_evaluated": 2, "skipped_rejected": 0}','{"iteration": 1, "commit": "1c9b3d169022473986a67357c04d7e5e47522327", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 1, "lines_removed": 1, "scanner": "static pattern + scope rules v1"}, "all_passed": true}','{"items": [{"severity": "blocking", "title": "Documented example fails for modified function `bulk_discount_percent`", "location": {"file": "shopcart/cart.py", "where": "bulk_discount_percent", "lines": [47, 57]}, "sources": ["simulated-diff", "simulated-spec"], "corroborated": true, "rules": ["documented-behaviour", "inconsistent-boundary"], "evidence_states": ["confirmed", "deterministic"], "probes": [">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n"], "suggestions": ["Make `bulk_discount_percent` satisfy every documented example, not only the reported one.", "Check whether line 57 needs the same `>` -> `>=` change."], "findings": [{"severity": "blocking", "rule": "documented-behaviour", "title": "Documented example fails for modified function `bulk_discount_percent`", "detail": "`bulk_discount_percent(50)` is documented to return `10.0` but returns `5.0` after the patch.", "file": "shopcart/cart.py", "line": 47, "function": "bulk_discount_percent", "evidence": "**********************************************************************\nFile \"probe\", line 2, in probe\nFailed example:\n    bulk_discount_percent(50)\nExpected:\n    10.0\nGot:\n    5.0\n\n", "suggestion": "Make `bulk_discount_percent` satisfy every documented example, not only the reported one.", "probe": ">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n", "reviewer": "simulated-spec", "confirmed": true, "probe_outcome": "mismatch", "evidence_state": "confirmed"}, {"severity": "major", "rule": "inconsistent-boundary", "title": "Same `>` boundary pattern left unchanged at line 57", "detail": "The patch changed `>` to `>=` at line 59 but `if quantity > 50:` in the same function still uses `>`.", "file": "shopcart/cart.py", "line": 57, "function": "bulk_discount_percent", "evidence": "", "suggestion": "Check whether line 57 needs the same `>` -> `>=` change.", "probe": null, "reviewer": "simulated-diff", "confirmed": null, "evidence_state": "deterministic"}], "id": "F1"}], "blocking_count": 1, "unresolved_count": 0, "signature": "068d6d75d031", "checks": [], "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "strategy": "build_on_previous", "probes": [">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n"], "focus": {"lines": {"shopcart/cart.py": [47, 57]}, "functions": ["bulk_discount_percent"]}}','068d6d75d031',1,'revise','Iteration 1: 1 blocking finding(s); sending feedback to the coding agent.',1.797889881426434756e+09,1.797889883912843943e+09);
INSERT INTO "iterations" VALUES(3,2,2,'passed','1c9b3d169022473986a67357c04d7e5e47522327','cff89adaac8698ca4a5421fa572e01decf34d19e','36826813d632e6b0','{"file": "shopcart/cart.py", "mutation": "line 57: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "build_on_previous", "base": "1c9b3d169022473986a67357c04d7e5e47522327", "addressed": ["F1"], "required_probes": 1, "candidates_evaluated": 1, "skipped_rejected": 0}','{"iteration": 2, "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [{"id": "P-d828a288", "source": ">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n", "passed": true, "output": "ok\n"}], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 2, "lines_removed": 2, "scanner": "static pattern + scope rules v1"}, "all_passed": true}','{"items": [], "blocking_count": 0, "unresolved_count": 0, "signature": null, "checks": [], "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "strategy": "build_on_previous", "probes": [], "focus": {"lines": {}, "functions": []}}',NULL,0,'pass','Iteration 2: no blocking findings and all deterministic checks are green.',1.797889884038957834e+09,1.797889886614502429e+09);
CREATE TABLE llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    iteration INTEGER,
    step TEXT NOT NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    execution TEXT NOT NULL,          -- real-local | real-cloud | simulated
    model TEXT NOT NULL,
    served_model TEXT,
    model_digest TEXT,
    model_details TEXT NOT NULL DEFAULT '{}',
    base_url TEXT,
    purpose TEXT,
    status TEXT NOT NULL,             -- ok | unavailable | model_missing | timeout | invalid_output | error
    error TEXT,
    started_at REAL NOT NULL,
    finished_at REAL,
    runtime_seconds REAL,
    load_seconds REAL,
    eval_seconds REAL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    done_reason TEXT,
    prompt_sha256 TEXT,
    response_sha256 TEXT,
    prompt TEXT,
    response TEXT
);
CREATE TABLE reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    iteration INTEGER NOT NULL,
    reviewer TEXT NOT NULL,
    adapter TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    simulated INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    findings TEXT NOT NULL DEFAULT '[]',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    seconds REAL NOT NULL DEFAULT 0,
    error TEXT,
    created_at REAL NOT NULL
, execution TEXT, model_digest TEXT, llm_call_id INTEGER, checks TEXT, analysis TEXT);
INSERT INTO "reviews" VALUES(1,1,1,'simulated-spec','simulated-spec','simulated','spec-conformance-v1',1,'approve','Checked 0 documented example(s) of modified functions; 0 finding(s).','[]',0,0,0.0,0.001,NULL,1.797889878590795756e+09,'simulated',NULL,NULL,'[]','');
INSERT INTO "reviews" VALUES(2,1,1,'simulated-diff','simulated-diff','simulated','diff-heuristics-v1',1,'approve','Reviewed 1 hunk(s), 2 changed line(s); 0 finding(s).','[]',0,0,0.0,0.001,NULL,1.797889878607212066e+09,'simulated',NULL,NULL,'[]','');
INSERT INTO "reviews" VALUES(3,2,1,'simulated-spec','simulated-spec','simulated','spec-conformance-v1',1,'request_changes','Checked 3 documented example(s) of modified functions; 1 finding(s).','[{"severity": "blocking", "rule": "documented-behaviour", "file": "shopcart/cart.py", "function": "bulk_discount_percent", "line": 47, "title": "Documented example fails for modified function `bulk_discount_percent`", "detail": "`bulk_discount_percent(50)` is documented to return `10.0` but returns `5.0` after the patch.", "evidence": "**********************************************************************\nFile \"probe\", line 2, in probe\nFailed example:\n    bulk_discount_percent(50)\nExpected:\n    10.0\nGot:\n    5.0\n\n", "probe": ">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n", "suggestion": "Make `bulk_discount_percent` satisfy every documented example, not only the reported one."}]',0,0,0.0,0.302,NULL,1.797889883669067859e+09,'simulated',NULL,NULL,'[]','');
INSERT INTO "reviews" VALUES(4,2,1,'simulated-diff','simulated-diff','simulated','diff-heuristics-v1',1,'approve','Reviewed 1 hunk(s), 2 changed line(s); 1 finding(s).','[{"severity": "major", "rule": "inconsistent-boundary", "file": "shopcart/cart.py", "function": "bulk_discount_percent", "line": 57, "title": "Same `>` boundary pattern left unchanged at line 57", "detail": "The patch changed `>` to `>=` at line 59 but `if quantity > 50:` in the same function still uses `>`.", "suggestion": "Check whether line 57 needs the same `>` -> `>=` change."}]',0,0,0.0,0.001,NULL,1.797889883684701442e+09,'simulated',NULL,NULL,'[]','');
INSERT INTO "reviews" VALUES(5,2,2,'simulated-spec','simulated-spec','simulated','spec-conformance-v1',1,'approve','Checked 3 documented example(s) of modified functions; 0 finding(s).','[]',0,0,0.0,0.299,NULL,1.797889886388896943e+09,'simulated',NULL,NULL,'[]','');
INSERT INTO "reviews" VALUES(6,2,2,'simulated-diff','simulated-diff','simulated','diff-heuristics-v1',1,'approve','Reviewed 2 hunk(s), 4 changed line(s); 0 finding(s).','[]',0,0,0.0,0.002,NULL,1.797889886488416195e+09,'simulated',NULL,NULL,'[]','');
CREATE TABLE steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    seq INTEGER NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    output TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    started_at REAL,
    finished_at REAL,
    UNIQUE(workflow_id, name)
);
INSERT INTO "steps" VALUES(1,1,0,'triage','triage','succeeded',1,'{"kind": "bug", "severity": "high", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}',NULL,1.797889874936348438e+09,1.797889875014442921e+09);
INSERT INTO "steps" VALUES(2,2,0,'triage','triage','succeeded',1,'{"kind": "bug", "severity": "medium", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}',NULL,1.797889879765511989e+09,1.797889879840173245e+09);
INSERT INTO "steps" VALUES(3,1,1,'requirements','requirements','succeeded',1,'{"title": "Free shipping not applied for orders of exactly $50", "type": "bug", "problem": "Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "cart.shipping()", "expected": "0.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}',NULL,1.797889875052195311e+09,1.797889875101049184e+09);
INSERT INTO "steps" VALUES(4,1,2,'plan','architecture','succeeded',1,'{"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-1", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}',NULL,1.797889875123086452e+09,1.797889875171143055e+09);
INSERT INTO "steps" VALUES(5,1,3,'workspace','infra','succeeded',1,'{"worktree": "/legacy-data/worktrees/wf-1", "branch": "sf/wf-1", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}',NULL,1.797889875194284915e+09,1.797889875428083659e+09);
INSERT INTO "steps" VALUES(6,1,4,'reproduce','qa','succeeded',1,'{"test_path": "tests/test_issue_1.py", "commit": "e753748922a673b7a1e2eb9bfb863fe38f76563b", "base_failure": "1 failed in 0.04s", "baseline": "17 passed in 0.02s"}',NULL,1.797889875451468945e+09,1.797889876466193675e+09);
INSERT INTO "steps" VALUES(7,1,5,'coding','coding','succeeded',1,'{"agent": "simulated-repair (deterministic, not an LLM)", "iteration": 1, "file": "shopcart/cart.py", "mutation": "line 36: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "fresh", "base": "e753748922a673b7a1e2eb9bfb863fe38f76563b", "addressed": [], "required_probes": 0, "candidates_evaluated": 3, "skipped_rejected": 0, "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "fingerprint": "6f9f00b3064a349c"}',NULL,1.797889876488184214e+09,1.797889877463482857e+09);
INSERT INTO "steps" VALUES(8,1,6,'testing','qa','succeeded',1,'{"iteration": 1, "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 1, "lines_removed": 1, "scanner": "static pattern + scope rules v1"}, "all_passed": true}',NULL,1.797889877485116481e+09,1797889878.4188);
INSERT INTO "steps" VALUES(9,1,7,'review','review-panel','succeeded',1,'{"iteration": 1, "reviews": [{"reviewer": "simulated-spec", "adapter": "simulated-spec", "provider": "simulated", "model": "spec-conformance-v1", "simulated": true, "technique": "executes docstring examples of every function the patch modifies", "verdict": "approve", "summary": "Checked 0 documented example(s) of modified functions; 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.001}, {"reviewer": "simulated-diff", "adapter": "simulated-diff", "provider": "simulated", "model": "diff-heuristics-v1", "simulated": true, "technique": "diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback", "verdict": "approve", "summary": "Reviewed 1 hunk(s), 2 changed line(s); 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.001}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}, "files_after": {"shopcart/cart.py": "\"\"\"Shopping cart with coupons and shipping.\"\"\"\nfrom dataclasses import dataclass, field\n\nFREE_SHIPPING_THRESHOLD = 50.0\nFLAT_SHIPPING = 4.99\nCOUPONS = {\"SAVE10\": 10.0, \"HALF\": 50.0}\n\n\n@dataclass\nclass LineItem:\n    sku: str\n    unit_price: float\n    quantity: int = 1\n\n    def subtotal(self) -> float:\n        return self.unit_price * self.quantity\n\n\n@dataclass\nclass Cart:\n    items: list = field(default_factory=list)\n\n    def add(self, sku: str, unit_price: float, quantity: int = 1) -> None:\n        if quantity <= 0:\n            raise ValueError(\"quantity must be positive\")\n        if unit_price < 0:\n            raise ValueError(\"unit_price must not be negative\")\n        self.items.append(LineItem(sku, unit_price, quantity))\n\n    def subtotal(self) -> float:\n        return round(sum(item.subtotal() for item in self.items), 2)\n\n    def shipping(self) -> float:\n        if not self.items:\n            return 0.0\n        if self.subtotal() >= FREE_SHIPPING_THRESHOLD:\n            return 0.0\n        return FLAT_SHIPPING\n\n    def total(self, discount_percent: float = 0.0) -> float:\n        if not 0 <= discount_percent <= 100:\n            raise ValueError(\"discount_percent must be between 0 and 100\")\n        discounted = self.subtotal() * (1 - discount_percent / 100)\n        return round(discounted + self.shipping(), 2)\n\n\ndef bulk_discount_percent(quantity: int) -> float:\n    \"\"\"Volume discount: 5% off for 10 or more units, 10% off for 50 or more units.\n\n    >>> bulk_discount_percent(9)\n    0.0\n    >>> bulk_discount_percent(10)\n    5.0\n    >>> bulk_discount_percent(50)\n    10.0\n    \"\"\"\n    if quantity > 50:\n        return 10.0\n    if quantity > 10:\n        return 5.0\n    return 0.0\n\n\ndef coupon_discount(code: str) -> float:\n    \"\"\"Return the discount percent for a coupon code, or 0.0 if the code is unknown.\"\"\"\n    return COUPONS.get(code.strip(), 0.0)\n"}}',NULL,1.797889878442397595e+09,1.797889878632996798e+09);
INSERT INTO "steps" VALUES(10,1,8,'feedback','aggregator','succeeded',1,'{"iteration": 1, "decision": "pass", "reason": "Iteration 1: no blocking findings and all deterministic checks are green.", "blocking_count": 0, "unresolved_count": 0, "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "items": 0, "strategy": "build_on_previous"}',NULL,1.797889878662752152e+09,1.797889878767307043e+09);
INSERT INTO "steps" VALUES(11,1,9,'quality_gate','quality-gate','succeeded',1,'{"status": "SUCCESS", "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "iterations": 1, "checks": {"repro_fails_on_base": {"ok": true, "note": "reproduction test failed on the base commit"}, "repro_passes": {"ok": true, "note": "reproduction test re-run on a775f380d7: 1 passed in 0.01s"}, "suite_passes": {"ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, "review_probes": {"ok": true, "note": "0/0 probes from review feedback pass"}, "scope": {"ok": true, "note": "changed files: shopcart/cart.py"}, "security": {"ok": true, "note": "0 scanner finding(s), none high"}, "loop_passed": {"ok": true, "note": "final iteration 1 decision: pass"}, "no_blocking_findings": {"ok": true, "note": "0 unresolved blocking finding(s) after evidence confirmation"}, "independent_reviews": {"ok": true, "note": "2 independent reviews completed in the final iteration"}, "reviews_inspected_change": {"ok": true, "note": "2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)"}, "no_unresolved_evidence": {"ok": true, "note": "0 finding(s) with unsupported or conflicting evidence"}, "reviewed_commit_is_final": {"ok": true, "note": "reviewed commit a775f380d7 vs final HEAD a775f380d7, worktree clean"}, "budget": {"ok": true, "note": "1/4 iterations, $0.0000 of $1.00"}}, "criteria": [{"criterion": "A reproduction test derived from the issue example fails on the base commit", "check": "repro_fails_on_base", "ok": true, "note": "reproduction test failed on the base commit"}, {"criterion": "The same test passes after the change", "check": "repro_passes", "ok": true, "note": "reproduction test re-run on a775f380d7: 1 passed in 0.01s"}, {"criterion": "The full existing test suite still passes", "check": "suite_passes", "ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, {"criterion": "Only the source files named in the plan are modified; tests are not modified by the coding agent", "check": "scope", "ok": true, "note": "changed files: shopcart/cart.py"}, {"criterion": "No security findings of high severity in the diff", "check": "security", "ok": true, "note": "0 scanner finding(s), none high"}, {"criterion": "A human approves the change before it is merged (System Factory never merges)", "check": "human_approval", "ok": true, "note": "enforced by the approval gate"}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}}',NULL,1.79788987879241681e+09,1.797889879718812227e+09);
INSERT INTO "steps" VALUES(12,1,10,'approval','human','succeeded',0,'{"decision": "approved", "actor": "legacy-approver", "comment": "looks right"}',NULL,1.797889879742337466e+09,1.797889887750620366e+09);
INSERT INTO "steps" VALUES(13,2,1,'requirements','requirements','succeeded',1,'{"title": "Bulk discount not applied when ordering exactly 10 units", "type": "bug", "problem": "The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "bulk_discount_percent(10)", "expected": "5.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}',NULL,1.797889879880274534e+09,1.79788987993130827e+09);
INSERT INTO "steps" VALUES(14,2,2,'plan','architecture','succeeded',1,'{"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-2", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}',NULL,1.79788987996316576e+09,1.797889880011523009e+09);
INSERT INTO "steps" VALUES(15,2,3,'workspace','infra','succeeded',1,'{"worktree": "/legacy-data/worktrees/wf-2", "branch": "sf/wf-2", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}',NULL,1797889880.03561,1.797889880275134325e+09);
INSERT INTO "steps" VALUES(16,2,4,'reproduce','qa','succeeded',1,'{"test_path": "tests/test_issue_2.py", "commit": "e862d62d7ddcf679bc91263ff1f915800661012a", "base_failure": "1 failed in 0.04s", "baseline": "17 passed in 0.02s"}',NULL,1.79788988029837513e+09,1.797889881362793208e+09);
INSERT INTO "steps" VALUES(17,2,5,'coding','coding','succeeded',1,'{"agent": "simulated-repair (deterministic, not an LLM)", "iteration": 2, "file": "shopcart/cart.py", "mutation": "line 57: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "build_on_previous", "base": "1c9b3d169022473986a67357c04d7e5e47522327", "addressed": ["F1"], "required_probes": 1, "candidates_evaluated": 1, "skipped_rejected": 0, "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "fingerprint": "36826813d632e6b0"}',NULL,1.797889884000642539e+09,1.797889884864375829e+09);
INSERT INTO "steps" VALUES(18,2,6,'testing','qa','succeeded',1,'{"iteration": 2, "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [{"id": "P-d828a288", "source": ">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n", "passed": true, "output": "ok\n"}], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 2, "lines_removed": 2, "scanner": "static pattern + scope rules v1"}, "all_passed": true}',NULL,1.797889884887211561e+09,1.79788988590842414e+09);
INSERT INTO "steps" VALUES(19,2,7,'review','review-panel','succeeded',1,'{"iteration": 2, "reviews": [{"reviewer": "simulated-spec", "adapter": "simulated-spec", "provider": "simulated", "model": "spec-conformance-v1", "simulated": true, "technique": "executes docstring examples of every function the patch modifies", "verdict": "approve", "summary": "Checked 3 documented example(s) of modified functions; 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.299}, {"reviewer": "simulated-diff", "adapter": "simulated-diff", "provider": "simulated", "model": "diff-heuristics-v1", "simulated": true, "technique": "diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback", "verdict": "approve", "summary": "Reviewed 2 hunk(s), 4 changed line(s); 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.002}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}, "files_after": {"shopcart/cart.py": "\"\"\"Shopping cart with coupons and shipping.\"\"\"\nfrom dataclasses import dataclass, field\n\nFREE_SHIPPING_THRESHOLD = 50.0\nFLAT_SHIPPING = 4.99\nCOUPONS = {\"SAVE10\": 10.0, \"HALF\": 50.0}\n\n\n@dataclass\nclass LineItem:\n    sku: str\n    unit_price: float\n    quantity: int = 1\n\n    def subtotal(self) -> float:\n        return self.unit_price * self.quantity\n\n\n@dataclass\nclass Cart:\n    items: list = field(default_factory=list)\n\n    def add(self, sku: str, unit_price: float, quantity: int = 1) -> None:\n        if quantity <= 0:\n            raise ValueError(\"quantity must be positive\")\n        if unit_price < 0:\n            raise ValueError(\"unit_price must not be negative\")\n        self.items.append(LineItem(sku, unit_price, quantity))\n\n    def subtotal(self) -> float:\n        return round(sum(item.subtotal() for item in self.items), 2)\n\n    def shipping(self) -> float:\n        if not self.items:\n            return 0.0\n        if self.subtotal() > FREE_SHIPPING_THRESHOLD:\n            return 0.0\n        return FLAT_SHIPPING\n\n    def total(self, discount_percent: float = 0.0) -> float:\n        if not 0 <= discount_percent <= 100:\n            raise ValueError(\"discount_percent must be between 0 and 100\")\n        discounted = self.subtotal() * (1 - discount_percent / 100)\n        return round(discounted + self.shipping(), 2)\n\n\ndef bulk_discount_percent(quantity: int) -> float:\n    \"\"\"Volume discount: 5% off for 10 or more units, 10% off for 50 or more units.\n\n    >>> bulk_discount_percent(9)\n    0.0\n    >>> bulk_discount_percent(10)\n    5.0\n    >>> bulk_discount_percent(50)\n    10.0\n    \"\"\"\n    if quantity >= 50:\n        return 10.0\n    if quantity >= 10:\n        return 5.0\n    return 0.0\n\n\ndef coupon_discount(code: str) -> float:\n    \"\"\"Return the discount percent for a coupon code, or 0.0 if the code is unknown.\"\"\"\n    return COUPONS.get(code.strip(), 0.0)\n"}}',NULL,1.797889885933335304e+09,1.797889886514467001e+09);
INSERT INTO "steps" VALUES(20,2,8,'feedback','aggregator','succeeded',1,'{"iteration": 2, "decision": "pass", "reason": "Iteration 2: no blocking findings and all deterministic checks are green.", "blocking_count": 0, "unresolved_count": 0, "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "items": 0, "strategy": "build_on_previous"}',NULL,1.797889886537770987e+09,1.797889886639757871e+09);
INSERT INTO "steps" VALUES(21,2,9,'quality_gate','quality-gate','succeeded',1,'{"status": "SUCCESS", "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "iterations": 2, "checks": {"repro_fails_on_base": {"ok": true, "note": "reproduction test failed on the base commit"}, "repro_passes": {"ok": true, "note": "reproduction test re-run on cff89adaac: 1 passed in 0.01s"}, "suite_passes": {"ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, "review_probes": {"ok": true, "note": "1/1 probes from review feedback pass"}, "scope": {"ok": true, "note": "changed files: shopcart/cart.py"}, "security": {"ok": true, "note": "0 scanner finding(s), none high"}, "loop_passed": {"ok": true, "note": "final iteration 2 decision: pass"}, "no_blocking_findings": {"ok": true, "note": "0 unresolved blocking finding(s) after evidence confirmation"}, "independent_reviews": {"ok": true, "note": "2 independent reviews completed in the final iteration"}, "reviews_inspected_change": {"ok": true, "note": "2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)"}, "no_unresolved_evidence": {"ok": true, "note": "0 finding(s) with unsupported or conflicting evidence"}, "reviewed_commit_is_final": {"ok": true, "note": "reviewed commit cff89adaac vs final HEAD cff89adaac, worktree clean"}, "budget": {"ok": true, "note": "2/4 iterations, $0.0000 of $1.00"}}, "criteria": [{"criterion": "A reproduction test derived from the issue example fails on the base commit", "check": "repro_fails_on_base", "ok": true, "note": "reproduction test failed on the base commit"}, {"criterion": "The same test passes after the change", "check": "repro_passes", "ok": true, "note": "reproduction test re-run on cff89adaac: 1 passed in 0.01s"}, {"criterion": "The full existing test suite still passes", "check": "suite_passes", "ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, {"criterion": "Only the source files named in the plan are modified; tests are not modified by the coding agent", "check": "scope", "ok": true, "note": "changed files: shopcart/cart.py"}, {"criterion": "No security findings of high severity in the diff", "check": "security", "ok": true, "note": "0 scanner finding(s), none high"}, {"criterion": "A human approves the change before it is merged (System Factory never merges)", "check": "human_approval", "ok": true, "note": "enforced by the approval gate"}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}}',NULL,1.797889886664471626e+09,1.797889887695769549e+09);
INSERT INTO "steps" VALUES(22,2,10,'approval','human','waiting',0,'{}',NULL,1.797889887719386817e+09,NULL);
INSERT INTO "steps" VALUES(23,3,0,'triage','triage','cancelled',0,'{}',NULL,NULL,1.797889887834508895e+09);
INSERT INTO "steps" VALUES(24,4,0,'triage','triage','succeeded',1,'{"kind": "bug", "severity": "medium", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}',NULL,1.797889887912642241e+09,1.79788988798852706e+09);
INSERT INTO "steps" VALUES(25,4,1,'requirements','requirements','succeeded',1,'{"title": "Bulk discount not applied when ordering exactly 10 units", "type": "bug", "problem": "The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "bulk_discount_percent(10)", "expected": "5.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}',NULL,1.797889888026822091e+09,1.797889888075475215e+09);
INSERT INTO "steps" VALUES(26,4,2,'plan','architecture','succeeded',1,'{"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-4", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}',NULL,1.797889888100166083e+09,1.797889888149155378e+09);
INSERT INTO "steps" VALUES(27,4,3,'workspace','infra','succeeded',1,'{"worktree": "/legacy-data/worktrees/wf-4", "branch": "sf/wf-4", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}',NULL,1.797889888171808004e+09,1.797889888404734612e+09);
INSERT INTO "steps" VALUES(28,4,4,'reproduce','qa','failed',2,'{}','reproduce: retries exhausted after 2 attempts; last error: INJECTED transient fault on attempt 2 (demo fault injection)',1.797889888433026553e+09,1.797889888780666352e+09);
INSERT INTO "steps" VALUES(29,4,5,'coding','coding','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(30,4,6,'testing','qa','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(31,4,7,'review','review-panel','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(32,4,8,'feedback','aggregator','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(33,4,9,'quality_gate','quality-gate','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(34,4,10,'approval','human','pending',0,'{}',NULL,NULL,NULL);
INSERT INTO "steps" VALUES(35,5,0,'triage','triage','pending',0,'{}',NULL,NULL,NULL);
CREATE TABLE test_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    iteration INTEGER,
    step TEXT NOT NULL,
    purpose TEXT NOT NULL,
    command TEXT NOT NULL,
    commit_sha TEXT,
    exit_code INTEGER NOT NULL,
    timed_out INTEGER NOT NULL DEFAULT 0,
    passed INTEGER,
    failed INTEGER,
    errors INTEGER,
    summary TEXT,
    seconds REAL NOT NULL,
    output_tail TEXT,
    created_at REAL NOT NULL
, backend TEXT);
INSERT INTO "test_runs" VALUES(1,1,NULL,'reproduce','suite','python -m pytest -q -p no:cacheprovider ','9538aec9ecd9fe940fb033954b4f95a5104ee72e',0,0,17,0,0,'17 passed in 0.02s',0.359,'.................                                                        [100%]
17 passed in 0.02s
',1.797889875923969746e+09,'local (process)');
INSERT INTO "test_runs" VALUES(2,1,NULL,'reproduce','tests/test_issue_1.py','python -m pytest -q -p no:cacheprovider tests/test_issue_1.py','9538aec9ecd9fe940fb033954b4f95a5104ee72e',1,0,0,1,0,'1 failed in 0.04s',0.36,'F                                                                        [100%]
================================== FAILURES ===================================
__________________________ test_issue_1_reproduction __________________________

    def test_issue_1_reproduction():
        result, output = run_example()
>       assert result.failed == 0, output
E       AssertionError: **********************************************************************
E         File "issue #1", line 4, in issue_1
E         Failed example:
E             cart.shipping()
E         Expected:
E             0.0
E         Got:
E             4.99
E         
E       assert 1 == 0
E        +  where 1 = TestResults(failed=1, attempted=4).failed

tests\test_issue_1.py:23: AssertionError
=========================== short test summary info ===========================
FAILED tests/test_issue_1.py::test_issue_1_reproduction - AssertionError: ***...
1 failed in 0.04s
',1.797889876332054376e+09,'local (process)');
INSERT INTO "test_runs" VALUES(3,1,1,'coding','suite','python -m pytest -q -p no:cacheprovider ','e753748922a673b7a1e2eb9bfb863fe38f76563b',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889877290047169e+09,'local (process)');
INSERT INTO "test_runs" VALUES(4,1,1,'testing','tests/test_issue_1.py','python -m pytest -q -p no:cacheprovider tests/test_issue_1.py','a775f380d734bc264416d3f8dc7c04acf0dcf10c',0,0,1,0,0,'1 passed in 0.01s',0.328,'.                                                                        [100%]
1 passed in 0.01s
',1.797889877937081814e+09,'local (process)');
INSERT INTO "test_runs" VALUES(5,1,1,'testing','suite','python -m pytest -q -p no:cacheprovider ','a775f380d734bc264416d3f8dc7c04acf0dcf10c',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889878318339586e+09,'local (process)');
INSERT INTO "test_runs" VALUES(6,1,1,'quality_gate','tests/test_issue_1.py','python -m pytest -q -p no:cacheprovider tests/test_issue_1.py','a775f380d734bc264416d3f8dc7c04acf0dcf10c',0,0,1,0,0,'1 passed in 0.01s',0.329,'.                                                                        [100%]
1 passed in 0.01s
',1.797889879206876516e+09,'local (process)');
INSERT INTO "test_runs" VALUES(7,1,1,'quality_gate','suite','python -m pytest -q -p no:cacheprovider ','a775f380d734bc264416d3f8dc7c04acf0dcf10c',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889879587563515e+09,'local (process)');
INSERT INTO "test_runs" VALUES(8,2,NULL,'reproduce','suite','python -m pytest -q -p no:cacheprovider ','9538aec9ecd9fe940fb033954b4f95a5104ee72e',0,0,17,0,0,'17 passed in 0.02s',0.328,'.................                                                        [100%]
17 passed in 0.02s
',1.797889880768837213e+09,'local (process)');
INSERT INTO "test_runs" VALUES(9,2,NULL,'reproduce','tests/test_issue_2.py','python -m pytest -q -p no:cacheprovider tests/test_issue_2.py','9538aec9ecd9fe940fb033954b4f95a5104ee72e',1,0,0,1,0,'1 failed in 0.04s',0.359,'F                                                                        [100%]
================================== FAILURES ===================================
__________________________ test_issue_2_reproduction __________________________

    def test_issue_2_reproduction():
        result, output = run_example()
>       assert result.failed == 0, output
E       AssertionError: **********************************************************************
E         File "issue #2", line 2, in issue_2
E         Failed example:
E             bulk_discount_percent(10)
E         Expected:
E             5.0
E         Got:
E             0.0
E         
E       assert 1 == 0
E        +  where 1 = TestResults(failed=1, attempted=2).failed

tests\test_issue_2.py:23: AssertionError
=========================== short test summary info ===========================
FAILED tests/test_issue_2.py::test_issue_2_reproduction - AssertionError: ***...
1 failed in 0.04s
',1.797889881227171182e+09,'local (process)');
INSERT INTO "test_runs" VALUES(10,2,1,'coding','suite','python -m pytest -q -p no:cacheprovider ','e862d62d7ddcf679bc91263ff1f915800661012a',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.7978898820855546e+09,'local (process)');
INSERT INTO "test_runs" VALUES(11,2,1,'testing','tests/test_issue_2.py','python -m pytest -q -p no:cacheprovider tests/test_issue_2.py','1c9b3d169022473986a67357c04d7e5e47522327',0,0,1,0,0,'1 passed in 0.01s',0.328,'.                                                                        [100%]
1 passed in 0.01s
',1.797889882725720167e+09,'local (process)');
INSERT INTO "test_runs" VALUES(12,2,1,'testing','suite','python -m pytest -q -p no:cacheprovider ','1c9b3d169022473986a67357c04d7e5e47522327',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889883111931801e+09,'local (process)');
INSERT INTO "test_runs" VALUES(13,2,2,'coding','suite','python -m pytest -q -p no:cacheprovider ','1c9b3d169022473986a67357c04d7e5e47522327',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889884692328692e+09,'local (process)');
INSERT INTO "test_runs" VALUES(14,2,2,'testing','tests/test_issue_2.py','python -m pytest -q -p no:cacheprovider tests/test_issue_2.py','cff89adaac8698ca4a5421fa572e01decf34d19e',0,0,1,0,0,'1 passed in 0.01s',0.329,'.                                                                        [100%]
1 passed in 0.01s
',1.797889885333066941e+09,'local (process)');
INSERT INTO "test_runs" VALUES(15,2,2,'testing','suite','python -m pytest -q -p no:cacheprovider ','cff89adaac8698ca4a5421fa572e01decf34d19e',0,0,18,0,0,'18 passed in 0.02s',0.329,'..................                                                       [100%]
18 passed in 0.02s
',1.797889885713054657e+09,'local (process)');
INSERT INTO "test_runs" VALUES(16,2,2,'quality_gate','tests/test_issue_2.py','python -m pytest -q -p no:cacheprovider tests/test_issue_2.py','cff89adaac8698ca4a5421fa572e01decf34d19e',0,0,1,0,0,'1 passed in 0.01s',0.313,'.                                                                        [100%]
1 passed in 0.01s
',1.797889887093779088e+09,'local (process)');
INSERT INTO "test_runs" VALUES(17,2,2,'quality_gate','suite','python -m pytest -q -p no:cacheprovider ','cff89adaac8698ca4a5421fa572e01decf34d19e',0,0,18,0,0,'18 passed in 0.02s',0.344,'..................                                                       [100%]
18 passed in 0.02s
',1.797889887476216555e+09,'local (process)');
CREATE TABLE tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    iteration INTEGER,
    step TEXT NOT NULL,
    role TEXT NOT NULL,
    llm_call_id INTEGER,
    tool TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    ok INTEGER NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    seconds REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id INTEGER NOT NULL REFERENCES issues(id),
    repo TEXT NOT NULL,
    kind TEXT,
    state TEXT NOT NULL,
    current_step TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    options TEXT NOT NULL DEFAULT '{}',
    budget TEXT NOT NULL DEFAULT '{}',
    usage TEXT NOT NULL DEFAULT '{}',
    data TEXT NOT NULL DEFAULT '{}',
    branch TEXT,
    worktree TEXT,
    base_commit TEXT,
    error TEXT,
    lease_owner TEXT,
    heartbeat_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
INSERT INTO "workflows" VALUES(1,1,'/legacy-data/repos/shopcart','bug','approved','approval',0,'{"runtime": "simulated"}','{"max_wall_seconds": 900, "max_candidate_evals": 400, "max_test_runs": 800, "max_iterations": 4, "max_loop_seconds": 600, "max_llm_tokens": 600000, "max_cost_usd": 1.0, "stall_window": 2}','{"candidate_evals": 3, "test_runs": 10, "llm_tokens": 0, "cost_usd": 0.0}','{"provenance": {"system_factory_version": "0.1.0", "source_revision": null, "source_dirty": null, "source_modified_files": [], "recorded_at": 1797889874.8673642}, "triage": {"kind": "bug", "severity": "high", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}, "requirements": {"title": "Free shipping not applied for orders of exactly $50", "type": "bug", "problem": "Customers whose cart is exactly $50.00 are charged $4.99 shipping, but our policy (see README) is that orders of $50 or more ship free. This is wrong and customers complain.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "cart.shipping()", "expected": "0.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}, "plan": {"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-1", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}, "workspace": {"worktree": "/legacy-data/worktrees/wf-1", "branch": "sf/wf-1", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}, "reproduce": {"test_path": "tests/test_issue_1.py", "commit": "e753748922a673b7a1e2eb9bfb863fe38f76563b", "base_failure": "1 failed in 0.04s", "baseline": "17 passed in 0.02s"}, "coding": {"agent": "simulated-repair (deterministic, not an LLM)", "iteration": 1, "file": "shopcart/cart.py", "mutation": "line 36: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "fresh", "base": "e753748922a673b7a1e2eb9bfb863fe38f76563b", "addressed": [], "required_probes": 0, "candidates_evaluated": 3, "skipped_rejected": 0, "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "fingerprint": "6f9f00b3064a349c"}, "testing": {"iteration": 1, "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 1, "lines_removed": 1, "scanner": "static pattern + scope rules v1"}, "all_passed": true}, "review": {"iteration": 1, "reviews": [{"reviewer": "simulated-spec", "adapter": "simulated-spec", "provider": "simulated", "model": "spec-conformance-v1", "simulated": true, "technique": "executes docstring examples of every function the patch modifies", "verdict": "approve", "summary": "Checked 0 documented example(s) of modified functions; 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.001}, {"reviewer": "simulated-diff", "adapter": "simulated-diff", "provider": "simulated", "model": "diff-heuristics-v1", "simulated": true, "technique": "diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback", "verdict": "approve", "summary": "Reviewed 1 hunk(s), 2 changed line(s); 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.001}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}, "files_after": {"shopcart/cart.py": "\"\"\"Shopping cart with coupons and shipping.\"\"\"\nfrom dataclasses import dataclass, field\n\nFREE_SHIPPING_THRESHOLD = 50.0\nFLAT_SHIPPING = 4.99\nCOUPONS = {\"SAVE10\": 10.0, \"HALF\": 50.0}\n\n\n@dataclass\nclass LineItem:\n    sku: str\n    unit_price: float\n    quantity: int = 1\n\n    def subtotal(self) -> float:\n        return self.unit_price * self.quantity\n\n\n@dataclass\nclass Cart:\n    items: list = field(default_factory=list)\n\n    def add(self, sku: str, unit_price: float, quantity: int = 1) -> None:\n        if quantity <= 0:\n            raise ValueError(\"quantity must be positive\")\n        if unit_price < 0:\n            raise ValueError(\"unit_price must not be negative\")\n        self.items.append(LineItem(sku, unit_price, quantity))\n\n    def subtotal(self) -> float:\n        return round(sum(item.subtotal() for item in self.items), 2)\n\n    def shipping(self) -> float:\n        if not self.items:\n            return 0.0\n        if self.subtotal() >= FREE_SHIPPING_THRESHOLD:\n            return 0.0\n        return FLAT_SHIPPING\n\n    def total(self, discount_percent: float = 0.0) -> float:\n        if not 0 <= discount_percent <= 100:\n            raise ValueError(\"discount_percent must be between 0 and 100\")\n        discounted = self.subtotal() * (1 - discount_percent / 100)\n        return round(discounted + self.shipping(), 2)\n\n\ndef bulk_discount_percent(quantity: int) -> float:\n    \"\"\"Volume discount: 5% off for 10 or more units, 10% off for 50 or more units.\n\n    >>> bulk_discount_percent(9)\n    0.0\n    >>> bulk_discount_percent(10)\n    5.0\n    >>> bulk_discount_percent(50)\n    10.0\n    \"\"\"\n    if quantity > 50:\n        return 10.0\n    if quantity > 10:\n        return 5.0\n    return 0.0\n\n\ndef coupon_discount(code: str) -> float:\n    \"\"\"Return the discount percent for a coupon code, or 0.0 if the code is unknown.\"\"\"\n    return COUPONS.get(code.strip(), 0.0)\n"}}, "feedback": {"iteration": 1, "decision": "pass", "reason": "Iteration 1: no blocking findings and all deterministic checks are green.", "blocking_count": 0, "unresolved_count": 0, "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "items": 0, "strategy": "build_on_previous"}, "quality_gate": {"status": "SUCCESS", "commit": "a775f380d734bc264416d3f8dc7c04acf0dcf10c", "iterations": 1, "checks": {"repro_fails_on_base": {"ok": true, "note": "reproduction test failed on the base commit"}, "repro_passes": {"ok": true, "note": "reproduction test re-run on a775f380d7: 1 passed in 0.01s"}, "suite_passes": {"ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, "review_probes": {"ok": true, "note": "0/0 probes from review feedback pass"}, "scope": {"ok": true, "note": "changed files: shopcart/cart.py"}, "security": {"ok": true, "note": "0 scanner finding(s), none high"}, "loop_passed": {"ok": true, "note": "final iteration 1 decision: pass"}, "no_blocking_findings": {"ok": true, "note": "0 unresolved blocking finding(s) after evidence confirmation"}, "independent_reviews": {"ok": true, "note": "2 independent reviews completed in the final iteration"}, "reviews_inspected_change": {"ok": true, "note": "2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)"}, "no_unresolved_evidence": {"ok": true, "note": "0 finding(s) with unsupported or conflicting evidence"}, "reviewed_commit_is_final": {"ok": true, "note": "reviewed commit a775f380d7 vs final HEAD a775f380d7, worktree clean"}, "budget": {"ok": true, "note": "1/4 iterations, $0.0000 of $1.00"}}, "criteria": [{"criterion": "A reproduction test derived from the issue example fails on the base commit", "check": "repro_fails_on_base", "ok": true, "note": "reproduction test failed on the base commit"}, {"criterion": "The same test passes after the change", "check": "repro_passes", "ok": true, "note": "reproduction test re-run on a775f380d7: 1 passed in 0.01s"}, {"criterion": "The full existing test suite still passes", "check": "suite_passes", "ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, {"criterion": "Only the source files named in the plan are modified; tests are not modified by the coding agent", "check": "scope", "ok": true, "note": "changed files: shopcart/cart.py"}, {"criterion": "No security findings of high severity in the diff", "check": "security", "ok": true, "note": "0 scanner finding(s), none high"}, {"criterion": "A human approves the change before it is merged (System Factory never merges)", "check": "human_approval", "ok": true, "note": "enforced by the approval gate"}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}}}','sf/wf-1','/legacy-data/worktrees/wf-1','9538aec9ecd9fe940fb033954b4f95a5104ee72e',NULL,NULL,1.79788987881904912e+09,1.797889874818164587e+09,1.797889887736874341e+09,1.797889874928840161e+09,1.79788987975035119e+09);
INSERT INTO "workflows" VALUES(2,2,'/legacy-data/repos/shopcart','bug','awaiting_approval','approval',0,'{"runtime": "simulated"}','{"max_wall_seconds": 900, "max_candidate_evals": 400, "max_test_runs": 800, "max_iterations": 4, "max_loop_seconds": 600, "max_llm_tokens": 600000, "max_cost_usd": 1.0, "stall_window": 2}','{"candidate_evals": 3, "test_runs": 23, "llm_tokens": 0, "cost_usd": 0.0}','{"provenance": {"system_factory_version": "0.1.0", "source_revision": null, "source_dirty": null, "source_modified_files": [], "recorded_at": 1797889874.9203954}, "triage": {"kind": "bug", "severity": "medium", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}, "requirements": {"title": "Bulk discount not applied when ordering exactly 10 units", "type": "bug", "problem": "The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "bulk_discount_percent(10)", "expected": "5.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}, "plan": {"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-2", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}, "workspace": {"worktree": "/legacy-data/worktrees/wf-2", "branch": "sf/wf-2", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}, "reproduce": {"test_path": "tests/test_issue_2.py", "commit": "e862d62d7ddcf679bc91263ff1f915800661012a", "base_failure": "1 failed in 0.04s", "baseline": "17 passed in 0.02s"}, "coding": {"agent": "simulated-repair (deterministic, not an LLM)", "iteration": 2, "file": "shopcart/cart.py", "mutation": "line 57: `>` -> `>=`", "tier": 1, "coder": "simulated-repair", "strategy": "build_on_previous", "base": "1c9b3d169022473986a67357c04d7e5e47522327", "addressed": ["F1"], "required_probes": 1, "candidates_evaluated": 1, "skipped_rejected": 0, "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "fingerprint": "36826813d632e6b0"}, "testing": {"iteration": 2, "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "repro_passed": true, "suite_passed": true, "repro_summary": "1 passed in 0.01s", "suite_summary": "18 passed in 0.02s", "repro_output": ".                                                                        [100%]\n1 passed in 0.01s\n", "suite_output": "..................                                                       [100%]\n18 passed in 0.02s\n", "probes": [{"id": "P-d828a288", "source": ">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(50)\n10.0\n", "passed": true, "output": "ok\n"}], "probes_passed": true, "security": {"passed": true, "findings": [], "files_changed": ["shopcart/cart.py"], "lines_added": 2, "lines_removed": 2, "scanner": "static pattern + scope rules v1"}, "all_passed": true}, "review": {"iteration": 2, "reviews": [{"reviewer": "simulated-spec", "adapter": "simulated-spec", "provider": "simulated", "model": "spec-conformance-v1", "simulated": true, "technique": "executes docstring examples of every function the patch modifies", "verdict": "approve", "summary": "Checked 3 documented example(s) of modified functions; 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.299}, {"reviewer": "simulated-diff", "adapter": "simulated-diff", "provider": "simulated", "model": "diff-heuristics-v1", "simulated": true, "technique": "diff heuristics: sibling patterns, scope, size, repeated solutions, unresolved feedback", "verdict": "approve", "summary": "Reviewed 2 hunk(s), 4 changed line(s); 0 finding(s).", "findings": [], "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "execution": null, "model_digest": null, "llm_call_id": null, "checks": [], "analysis": "", "seconds": 0.002}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}, "files_after": {"shopcart/cart.py": "\"\"\"Shopping cart with coupons and shipping.\"\"\"\nfrom dataclasses import dataclass, field\n\nFREE_SHIPPING_THRESHOLD = 50.0\nFLAT_SHIPPING = 4.99\nCOUPONS = {\"SAVE10\": 10.0, \"HALF\": 50.0}\n\n\n@dataclass\nclass LineItem:\n    sku: str\n    unit_price: float\n    quantity: int = 1\n\n    def subtotal(self) -> float:\n        return self.unit_price * self.quantity\n\n\n@dataclass\nclass Cart:\n    items: list = field(default_factory=list)\n\n    def add(self, sku: str, unit_price: float, quantity: int = 1) -> None:\n        if quantity <= 0:\n            raise ValueError(\"quantity must be positive\")\n        if unit_price < 0:\n            raise ValueError(\"unit_price must not be negative\")\n        self.items.append(LineItem(sku, unit_price, quantity))\n\n    def subtotal(self) -> float:\n        return round(sum(item.subtotal() for item in self.items), 2)\n\n    def shipping(self) -> float:\n        if not self.items:\n            return 0.0\n        if self.subtotal() > FREE_SHIPPING_THRESHOLD:\n            return 0.0\n        return FLAT_SHIPPING\n\n    def total(self, discount_percent: float = 0.0) -> float:\n        if not 0 <= discount_percent <= 100:\n            raise ValueError(\"discount_percent must be between 0 and 100\")\n        discounted = self.subtotal() * (1 - discount_percent / 100)\n        return round(discounted + self.shipping(), 2)\n\n\ndef bulk_discount_percent(quantity: int) -> float:\n    \"\"\"Volume discount: 5% off for 10 or more units, 10% off for 50 or more units.\n\n    >>> bulk_discount_percent(9)\n    0.0\n    >>> bulk_discount_percent(10)\n    5.0\n    >>> bulk_discount_percent(50)\n    10.0\n    \"\"\"\n    if quantity >= 50:\n        return 10.0\n    if quantity >= 10:\n        return 5.0\n    return 0.0\n\n\ndef coupon_discount(code: str) -> float:\n    \"\"\"Return the discount percent for a coupon code, or 0.0 if the code is unknown.\"\"\"\n    return COUPONS.get(code.strip(), 0.0)\n"}}, "feedback": {"iteration": 2, "decision": "pass", "reason": "Iteration 2: no blocking findings and all deterministic checks are green.", "blocking_count": 0, "unresolved_count": 0, "inspected_reviews": {"simulated-spec": "deterministic technique", "simulated-diff": "deterministic technique"}, "items": 0, "strategy": "build_on_previous"}, "quality_gate": {"status": "SUCCESS", "commit": "cff89adaac8698ca4a5421fa572e01decf34d19e", "iterations": 2, "checks": {"repro_fails_on_base": {"ok": true, "note": "reproduction test failed on the base commit"}, "repro_passes": {"ok": true, "note": "reproduction test re-run on cff89adaac: 1 passed in 0.01s"}, "suite_passes": {"ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, "review_probes": {"ok": true, "note": "1/1 probes from review feedback pass"}, "scope": {"ok": true, "note": "changed files: shopcart/cart.py"}, "security": {"ok": true, "note": "0 scanner finding(s), none high"}, "loop_passed": {"ok": true, "note": "final iteration 2 decision: pass"}, "no_blocking_findings": {"ok": true, "note": "0 unresolved blocking finding(s) after evidence confirmation"}, "independent_reviews": {"ok": true, "note": "2 independent reviews completed in the final iteration"}, "reviews_inspected_change": {"ok": true, "note": "2 review(s) did observable work on the change (executed checks, located findings or a deterministic technique)"}, "no_unresolved_evidence": {"ok": true, "note": "0 finding(s) with unsupported or conflicting evidence"}, "reviewed_commit_is_final": {"ok": true, "note": "reviewed commit cff89adaac vs final HEAD cff89adaac, worktree clean"}, "budget": {"ok": true, "note": "2/4 iterations, $0.0000 of $1.00"}}, "criteria": [{"criterion": "A reproduction test derived from the issue example fails on the base commit", "check": "repro_fails_on_base", "ok": true, "note": "reproduction test failed on the base commit"}, {"criterion": "The same test passes after the change", "check": "repro_passes", "ok": true, "note": "reproduction test re-run on cff89adaac: 1 passed in 0.01s"}, {"criterion": "The full existing test suite still passes", "check": "suite_passes", "ok": true, "note": "full suite re-run: 18 passed in 0.02s"}, {"criterion": "Only the source files named in the plan are modified; tests are not modified by the coding agent", "check": "scope", "ok": true, "note": "changed files: shopcart/cart.py"}, {"criterion": "No security findings of high severity in the diff", "check": "security", "ok": true, "note": "0 scanner finding(s), none high"}, {"criterion": "A human approves the change before it is merged (System Factory never merges)", "check": "human_approval", "ok": true, "note": "enforced by the approval gate"}], "diversity": {"reviewers": 2, "real_model_reviewers": 0, "real_providers": [], "real_models": [], "real_provider_diversity": false, "label": "SIMULATED: no real models; reviewers are independent by technique, not by model diversity"}}}','sf/wf-2','/legacy-data/worktrees/wf-2','9538aec9ecd9fe940fb033954b4f95a5104ee72e',NULL,NULL,1.797889886702818393e+09,1.797889874874410153e+09,1.797889887726720571e+09,1.797889879757506847e+09,1.797889887726720571e+09);
INSERT INTO "workflows" VALUES(3,3,'/legacy-data/repos/shopcart',NULL,'cancelled',NULL,1,'{"runtime": "simulated"}','{"max_wall_seconds": 900, "max_candidate_evals": 400, "max_test_runs": 800, "max_iterations": 4, "max_loop_seconds": 600, "max_llm_tokens": 600000, "max_cost_usd": 1.0, "stall_window": 2}','{"candidate_evals": 0, "test_runs": 0, "llm_tokens": 0, "cost_usd": 0.0}','{"provenance": {"system_factory_version": "0.1.0", "source_revision": null, "source_dirty": null, "source_modified_files": [], "recorded_at": 1797889887.8094769}}',NULL,NULL,NULL,NULL,NULL,NULL,1.797889887763847113e+09,1.797889887842017174e+09,NULL,1.797889887842017174e+09);
INSERT INTO "workflows" VALUES(4,4,'/legacy-data/repos/shopcart','bug','failed','reproduce',0,'{"runtime": "simulated", "faults": {"reproduce": 9}}','{"max_wall_seconds": 900, "max_candidate_evals": 400, "max_test_runs": 800, "max_iterations": 4, "max_loop_seconds": 600, "max_llm_tokens": 600000, "max_cost_usd": 1.0, "stall_window": 2}','{"candidate_evals": 0, "test_runs": 0, "llm_tokens": 0, "cost_usd": 0.0}','{"provenance": {"system_factory_version": "0.1.0", "source_revision": null, "source_dirty": null, "source_modified_files": [], "recorded_at": 1797889887.8966455}, "triage": {"kind": "bug", "severity": "medium", "confidence": 1.0, "scores": {"bug": 5, "feature": 0, "support": 0}, "components": ["shopcart/cart.py"], "has_reproduction_example": true, "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}, "requirements": {"title": "Bulk discount not applied when ordering exactly 10 units", "type": "bug", "problem": "The README and docstring promise 5% off for 10 or more units, but an order of exactly 10 units gets no discount. This is wrong.", "generator": "template PRD v1 (deterministic)", "expected_behavior": [{"call": "bulk_discount_percent(10)", "expected": "5.0"}], "acceptance_criteria": ["A reproduction test derived from the issue example fails on the base commit", "The same test passes after the change", "The full existing test suite still passes", "Only the source files named in the plan are modified; tests are not modified by the coding agent", "No security findings of high severity in the diff", "A human approves the change before it is merged (System Factory never merges)"]}, "plan": {"target_files": ["shopcart/cart.py"], "steps": ["Create isolated git worktree on branch sf/wf-4", "Run baseline test suite on base commit", "Generate reproduction test from issue example; confirm it fails; commit it", "Search-based repair restricted to: shopcart/cart.py (breadth escalates per attempt)", "Re-run reproduction test and full suite; capture evidence", "Security scan + review of the fix diff", "Stop and wait for human approval (no merge, no deploy)"], "test_strategy": "fail-before / pass-after reproduction test + full regression suite", "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."], "planner": "template planner v1 (deterministic)"}, "workspace": {"worktree": "/legacy-data/worktrees/wf-4", "branch": "sf/wf-4", "base_commit": "9538aec9ecd9fe940fb033954b4f95a5104ee72e"}}','sf/wf-4','/legacy-data/worktrees/wf-4','9538aec9ecd9fe940fb033954b4f95a5104ee72e','reproduce: retries exhausted after 2 attempts; last error: INJECTED transient fault on attempt 2 (demo fault injection)',NULL,1.79788988876022458e+09,1.797889887847727299e+09,1.797889888792236804e+09,1.797889887904645204e+09,1.797889888792236804e+09);
INSERT INTO "workflows" VALUES(5,5,'/legacy-data/repos/shopcart',NULL,'running',NULL,0,'{"runtime": "simulated"}','{"max_wall_seconds": 900, "max_candidate_evals": 400, "max_test_runs": 800, "max_iterations": 4, "max_loop_seconds": 600, "max_llm_tokens": 600000, "max_cost_usd": 1.0, "stall_window": 2}','{"candidate_evals": 0, "test_runs": 0, "llm_tokens": 0, "cost_usd": 0.0}','{"provenance": {"system_factory_version": "0.1.0", "source_revision": null, "source_dirty": null, "source_modified_files": [], "recorded_at": 1797889888.8563695}}',NULL,NULL,NULL,NULL,'worker-legacy-crashed',1.797889888864374876e+09,1.797889888809627295e+09,1.797889888864374876e+09,1.797889888864374876e+09,NULL);
CREATE INDEX idx_events_wf ON events(workflow_id, id);
CREATE INDEX idx_steps_wf ON steps(workflow_id, seq);
CREATE INDEX idx_wf_state ON workflows(state);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('issues',5);
INSERT INTO "sqlite_sequence" VALUES('workflows',5);
INSERT INTO "sqlite_sequence" VALUES('events',118);
INSERT INTO "sqlite_sequence" VALUES('steps',35);
INSERT INTO "sqlite_sequence" VALUES('attempts',30);
INSERT INTO "sqlite_sequence" VALUES('evidence',36);
INSERT INTO "sqlite_sequence" VALUES('test_runs',17);
INSERT INTO "sqlite_sequence" VALUES('iterations',3);
INSERT INTO "sqlite_sequence" VALUES('reviews',6);
INSERT INTO "sqlite_sequence" VALUES('approvals',1);
COMMIT;