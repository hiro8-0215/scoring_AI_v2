/**
 * ============================================================================
 * Python課題 自動採点AI — Google Apps Script (GAS) ブリッジ専用スクリプト
 * ============================================================================
 * 【役割】
 *   1. 先生のGoogleドライブから今年度新規作成された学生Colab (sb1{YY}q_*.ipynb) だけを収集
 *   2. ローカルPCのWASIサンドボックス＋ローカルAIで採点した結果を受け取り、
 *      Googleスプレッドシート (YYYY年度_Python課題_採点結果) を自動生成して共有する
 *
 * 【初回デプロイ手順（1回のみ）】
 *   1. https://script.google.com/home で「新しいプロジェクト」を作成し、このコードを全文貼り付けて保存
 *   2. 右上「デプロイ」→「新しいデプロイ」→ 種類「ウェブアプリ」
 *      - 次のユーザーとして実行: 自分
 *      - アクセスできるユーザー: 全員
 *   3. 発行されたURL (https://script.google.com/macros/s/.../exec) を PC側の Setup.cmd に入力
 */

const SHEET_HEADERS = [
  "名前",
  "自販機",
  "oxゲーム",
  "じゃんけん",
  "合計",
  "自販機:理由",
  "oxゲーム:理由",
  "じゃんけん:理由",
  "要確認",
  "Colab URL",
  "ファイル作成日"
];

function doPost(e) {
  try {
    const req = JSON.parse((e && e.postData && e.postData.contents) ? e.postData.contents : "{}");
    const action = req.action || "ping";

    // 0. 疎通確認（Setup.cmd の接続テスト用）
    if (action === "ping") {
      return jsonResponse_({
        ok: true,
        service: "scoring_AI_gas_bridge",
        year: new Date().getFullYear(),
        default_prefix: getDefaultPrefix_()
      });
    }

    // 1. 今年度新規作成された未採点Colabファイルだけを検索・取得
    if (action === "list_and_fetch") {
      const props = PropertiesService.getScriptProperties();
      const gradedMap = JSON.parse(props.getProperty("GRADED_FILE_IDS") || "{}");
      const query = (!req.query || req.query === "auto") ? getDefaultPrefix_() : String(req.query);
      const createdWithinDays = Number(req.created_within_days || 300);
      const files = findCurrentYearColabFiles_(
        query,
        gradedMap,
        Boolean(req.regrade_current_year),
        createdWithinDays
      );

      const notebooks = files.map(f => {
        const file = DriveApp.getFileById(f.id);
        return {
          file_id: f.id,
          name: f.name,
          colab_url: "https://colab.research.google.com/drive/" + f.id,
          created_at: Utilities.formatDate(new Date(f.created), "Asia/Tokyo", "yyyy-MM-dd HH:mm"),
          notebook_json: JSON.parse(file.getBlob().getDataAsString("UTF-8"))
        };
      });

      return jsonResponse_({
        ok: true,
        query: query,
        count: notebooks.length,
        notebooks: notebooks
      });
    }

    // 2. ローカルPCの採点結果を新規スプレッドシートへ出力し、登録メアド＆Colab作成者へ自動共有
    if (action === "write_results") {
      const year = new Date().getFullYear();
      const title = req.sheet_title || (year + "年度_Python課題_採点結果");
      const ss = SpreadsheetApp.create(title);
      const sheet = ss.getActiveSheet();

      // ヘッダー設定
      sheet.getRange(1, 1, 1, SHEET_HEADERS.length).setValues([SHEET_HEADERS]);
      sheet.getRange(1, 1, 1, SHEET_HEADERS.length)
        .setFontWeight("bold")
        .setBackground("#e2e8f0");
      sheet.setFrozenRows(1);

      const results = req.results || [];
      const rows = results.map(r => [
        r.student,
        r.scores.VM,
        r.scores.OX,
        r.scores.RPS,
        r.total_score,
        r.reasons.VM || "",
        r.reasons.OX || "",
        r.reasons.RPS || "",
        Boolean(r.needs_review),
        r.colab_url || "",
        r.created_at || ""
      ]);

      if (rows.length > 0) {
        sheet.getRange(2, 1, rows.length, SHEET_HEADERS.length).setValues(rows);
      }

      // 採点済みIDを記録（次回以降の過年度・重複採点防止）
      const props = PropertiesService.getScriptProperties();
      const gradedMap = JSON.parse(props.getProperty("GRADED_FILE_IDS") || "{}");
      const fileIds = [];
      results.forEach(r => {
        if (r.file_id) {
          gradedMap[r.file_id] = year;
          fileIds.push(r.file_id);
        }
      });
      props.setProperty("GRADED_FILE_IDS", JSON.stringify(gradedMap));

      // 自動共有（指定メアド全員 ＋ Colab元オーナー ＋ 親フォルダ配置）
      const sharedList = autoShareSpreadsheet_(ss, fileIds, req.share_emails || []);

      return jsonResponse_({
        ok: true,
        written: rows.length,
        spreadsheet_url: ss.getUrl(),
        spreadsheet_name: ss.getName(),
        shared_with: sharedList
      });
    }

    throw new Error("未対応の action です: " + action);
  } catch (err) {
    return jsonResponse_({ ok: false, error: err.message });
  }
}

function getDefaultPrefix_() {
  const yy = String(new Date().getFullYear() % 100).padStart(2, "0");
  return "sb1" + yy + "q_";
}

function jsonResponse_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function findCurrentYearColabFiles_(queryOrUrl, gradedMap, includeAlreadyGraded, createdWithinDays) {
  const cutoffMs = Date.now() - createdWithinDays * 24 * 60 * 60 * 1000;
  const allFiles = findColabFiles_(queryOrUrl);
  return allFiles.filter(f => {
    if (!includeAlreadyGraded && gradedMap && gradedMap[f.id]) {
      return false;
    }
    return f.created >= cutoffMs;
  });
}

function findColabFiles_(queryOrUrl) {
  const folderMatch = String(queryOrUrl).match(/\/folders\/([a-zA-Z0-9_-]{20,})/);
  const folderId = folderMatch ? folderMatch[1] : null;
  const results = [];
  let it = null;

  if (folderId) {
    it = DriveApp.getFolderById(folderId).getFiles();
  } else {
    const safeQ = String(queryOrUrl).replace(/'/g, "\\'");
    it = DriveApp.searchFiles("title contains '" + safeQ + "' and trashed = false");
  }

  while (it.hasNext()) {
    const f = it.next();
    const name = f.getName();
    if ((name.endsWith(".ipynb") || f.getMimeType().indexOf("colaboratory") !== -1) && name.indexOf("checkpoint") === -1) {
      results.push({
        id: f.getId(),
        name: name,
        created: f.getDateCreated().getTime()
      });
    }
  }
  results.sort((a, b) => a.name.localeCompare(b.name));
  return results;
}

function autoShareSpreadsheet_(ss, fileIds, extraEmails) {
  const ssFile = DriveApp.getFileById(ss.getId());
  const shared = {};
  const myEmail = Session.getActiveUser().getEmail();
  if (myEmail) shared[myEmail] = true;
  const added = [];

  // 1. PC設定で指定されたメアド全員に編集権限を付与
  (extraEmails || []).forEach(em => {
    const clean = String(em || "").trim();
    if (clean && !shared[clean]) {
      try {
        ss.addEditor(clean);
        shared[clean] = true;
        added.push(clean);
      } catch (e) {}
    }
  });

  // 2. Colabファイルのオーナー（先生）を自動検出して共有 ＋ 親フォルダにも配置
  for (let i = 0; i < fileIds.length; i++) {
    try {
      const f = DriveApp.getFileById(fileIds[i]);
      const owner = f.getOwner();
      if (owner && owner.getEmail()) {
        const ownerEmail = owner.getEmail();
        if (!shared[ownerEmail]) {
          ss.addEditor(ownerEmail);
          shared[ownerEmail] = true;
          added.push(ownerEmail);
        }
      }
      if (i === 0) {
        const parents = f.getParents();
        if (parents.hasNext()) {
          try { ssFile.moveTo(parents.next()); } catch (moveErr) {}
        }
      }
    } catch (e) {}
  }
  return added;
}
