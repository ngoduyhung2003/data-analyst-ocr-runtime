function acceptOhlcNov27Sandbox() {
  // EOD evidence: production Market_Scan_OHLC, SSI-V3 daily candles for GEL, BKC, SBH and HHP retrieved 19:14:54–57 +07. Daily_Reports row 9, PARTIAL.
  const task = {taskId:'OHLC_V32_20261127', targetSession:'2026-11-27', previousSession:'2026-11-26', expectedSymbols:48, expectedCandles:952, maxSymbols:192, interruptSeq:null, interruptAfterMs:150000, limits:{executions:2,auth:2,ohlc:200,directory:3}, eodConfirmed:true};
  const read = () => JSON.parse(PropertiesService.getScriptProperties().getProperty('OHLC_V32_ACTIVE') || 'null');
  const before = read();
  Logger.log(JSON.stringify({event:'ACCEPT_BEFORE',control:before}));
  try { return oaRunSandboxTask_(task); }
  finally { Logger.log(JSON.stringify({event:'ACCEPT_AFTER',control:read()})); }
}