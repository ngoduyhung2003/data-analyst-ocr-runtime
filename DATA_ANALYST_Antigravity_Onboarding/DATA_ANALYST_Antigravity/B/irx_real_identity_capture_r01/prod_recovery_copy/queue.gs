function xuLyHangDoi() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) throw new Error('Worker khác đang chạy.');
  try {
    if (!PropertiesService.getScriptProperties().getProperty('GEMINI_API_KEY')) {
      throw new Error('Thiếu GEMINI_API_KEY.');
    }
    const s = daSheets_();
    const rows = s.req.getDataRange().getValues();
    const existing = s.res.getLastRow() > 1
      ? s.res.getRange(2,1,s.res.getLastRow()-1,2).getDisplayValues() : [];
    const seenIds = new Set(existing.map(r=>String(r[0])));
    const seenRequests = new Set(existing.map(r=>String(r[1])));
    let count = 0;
    const alerts = [];
    for (let i=1; i<rows.length && count<DA.maxPerRun; i++) {
      const row = rows[i];
      const requestId=String(row[0] || '').trim();
      if (row[7]!=='PENDING' || row[9]!=='Gemini API' || !requestId) continue;
      const sheetRow=i+1;
      const resultId='APIRES-'+requestId;
      const attempts=Number(row[13]) || 0;
      const nowMs=Date.now();
      if(!daRetryV4IsDue_(row[15],nowMs)) {
        Logger.log('RETRY_V4_WAIT: '+requestId+' | next='+daRetryV4Until_(row[15]));
        continue;
      }
      if(attempts>=DA_RETRY4.maxAttempts) {
        s.req.getRange(sheetRow,8).setValue('FAILED');
        daLog_(s.logs,requestId,'RETRY_EXHAUSTED','PENDING','FAILED',
          'Đã đạt giới hạn '+DA_RETRY4.maxAttempts+' lần gọi; không tự gọi API tiếp.');
        continue;
      }
      count++;
      let claimed=false;
      try {
        if(!/^[A-Za-z0-9_-]{1,100}$/.test(requestId))
          throw new Error('request_id chứa ký tự không hợp lệ.');
        if(seenIds.has(resultId) || seenRequests.has(requestId))
          throw new Error('Đã có kết quả cho request_id này; không ghi trùng.');
        if(!String(row[6]||'').trim()) throw new Error('Thiếu prompt.');
        s.req.getRange(sheetRow,8).setValue('PROCESSING');
        s.req.getRange(sheetRow,11).setValue(daNow_());
        s.req.getRange(sheetRow,14).setValue(attempts+1);
        claimed=true;
        daLog_(s.logs,requestId,'CLAIMED','PENDING','PROCESSING','Đã nhận yêu cầu');

        // SYSTEM_TEST và OTHER dùng luồng cũ; STOCK_ANALYSIS/MARKET_BRIEF dùng Gemini V2.
        let output;
        if (row[3] === 'STOCK_ANALYSIS' || row[3] === 'MARKET_BRIEF') {
          output = daAnalyzeV2_(row);
        } else {
          const answer=daGeminiForQueue_(() => daCallGemini_(String(row[6])));
          output={asOf:'',summary:answer,evidence:'Phản hồi AI; chưa xác minh.',
            bull:'',bear:'',risks:'',conclusion:'Chỉ phục vụ nghiên cứu.',
            sources:'',verification:'UNVERIFIED',notes:'Worker tương thích V1.'};
        }
        const finished=daNow_();
        s.res.appendRow([
          resultId,requestId,DA.model,finished,String(row[4]||''),output.asOf,
          daText_(output.summary),daText_(output.evidence),daText_(output.bull),
          daText_(output.bear),daText_(output.risks),daText_(output.conclusion),
          daText_(output.sources),output.verification,daText_(output.notes)
        ]);
        const last=s.res.getLastRow();
        if (s.res.getRange(last,1).getDisplayValue()!==resultId ||
            s.res.getRange(last,2).getDisplayValue()!==requestId)
          throw new Error('Không xác minh được kết quả sau ghi.');
        seenIds.add(resultId);seenRequests.add(requestId);
        s.req.getRange(sheetRow,12).setValue(finished);
        s.req.getRange(sheetRow,13).setValue(resultId);
        s.req.getRange(sheetRow,15).clearContent();
        if(daRetryV4Until_(row[15]))
          s.req.getRange(sheetRow,16).setValue(daRetryV4CleanNotes_(row[15]));
        s.req.getRange(sheetRow,8).setValue('DONE');
        daLog_(s.logs,requestId,'DONE','PROCESSING','DONE','Đã ghi '+resultId);
        if (row[3] === 'STOCK_ANALYSIS' ||
            (row[3] === 'MARKET_BRIEF' && !daEodDayFromId_(requestId))) {
          daAlertQueue_(alerts, 'AI_Results', requestId);
        }
      } catch (err) {
        if (claimed) {
          const message=String(err.message||err);
          const http=daRetryV4HttpCode_(err);
          const formatKind=daSchema46RetryKind_(err);
          const attemptsDone=attempts+1;
          s.req.getRange(sheetRow,12).setValue(daNow_());
          s.req.getRange(sheetRow,15).setValue(daText_(message).slice(0,450));
          if(http && attemptsDone<DA_RETRY4.maxAttempts) {
            const retry=daRetryV4Schedule_(row[15],attemptsDone,new Date());
            s.req.getRange(sheetRow,16).setValue(retry.notes);
            s.req.getRange(sheetRow,8).setValue('PENDING');
            daLog_(s.logs,requestId,'RETRY_SCHEDULED','PROCESSING','PENDING',
              'Gemini HTTP '+http+' | lần '+attemptsDone+'/'+DA_RETRY4.maxAttempts+
              ' | thử lại sau '+retry.delayMinutes+' phút, không trước '+retry.until+
              ' | '+message.slice(0,160));
          } else if(formatKind && attemptsDone<DA_SCHEMA46.maxFormatAttempts) {
            // Retry lỗi nội dung có giới hạn; vẫn dùng chung ghi hẹn V4, KHÔNG tạo trigger.
            const retry=daRetryV4Schedule_(row[15],attemptsDone,new Date());
            s.req.getRange(sheetRow,16).setValue(retry.notes);
            s.req.getRange(sheetRow,8).setValue('PENDING');
            daLog_(s.logs,requestId,'RETRY_SCHEMA_SCHEDULED','PROCESSING','PENDING',
              formatKind+' | lần '+attemptsDone+'/'+DA_SCHEMA46.maxFormatAttempts+
              ' | thử sau '+retry.delayMinutes+' phút, không trước '+retry.until+
              ' | '+message.slice(0,190));
          } else {
            if(daRetryV4Until_(row[15]))
              s.req.getRange(sheetRow,16).setValue(daRetryV4CleanNotes_(row[15]));
            s.req.getRange(sheetRow,8).setValue('FAILED');
            daLog_(s.logs,requestId,(http||formatKind)?'RETRY_EXHAUSTED':'ERROR',
              'PROCESSING','FAILED',message+
              (http?' | đã đạt giới hạn '+DA_RETRY4.maxAttempts+' lần gọi.':
                formatKind?' | đã đạt giới hạn '+DA_SCHEMA46.maxFormatAttempts+' lần thử cấu trúc/nguồn.':''));
            if (err.daGeminiFailure || formatKind) {
              daAlertQueue_(alerts, 'GEMINI_FAILED', requestId);
            }
          }
        } else {
          Logger.log('DA_REQUEST_REJECTED: '+requestId+' '+String(err.message||err).slice(0,160));
        }
      }
    }
    // Đồng bộ báo cáo sau khi Gemini xử lý; tự khôi phục nếu lượt trước ghi AI_Results
    // thành công nhưng chưa ghi Daily_Reports. Không ghi vào danh mục hay giao dịch.
    try {
      const n=daEodSyncFinishedReports_(alerts);
      if(n) Logger.log('EOD_REPORT_SYNC: '+n+' báo cáo mới.');
    } catch(e) {
      Logger.log('EOD_REPORT_SYNC_ERROR: '+String(e.message||e).slice(0,250));
    }
    daDeliverAlerts_(alerts);
    Logger.log('DA_AI_V2: đã xử lý '+count+' yêu cầu PENDING.');
  } finally {lock.releaseLock();}
}

/** Chỉ chạy sau khi bài thử và quyền Google thành công. */
function xuLyHangDoi5Phut() {
  try { xuLyHangDoi(); } finally { da5Tick_(); }
}

