# forKOC 2027
個人／經紀公司建檔、手機簽署、三份原版 PDF 匯出。

## 部署
單一 Python 程序，設定 LINE_ADMIN_USER_IDS（原 LINE Login channel 的授權管理員 user ID，逗號分隔）及 PUBLIC_BASE_URL=https://koc.beybey.app。LINE 登入共用 Liaoliao-open Worker 的既有 /auth/callback，須先將該專案 forkoc-sso 分支的 broker 更新部署。VPS 不須 LINE_CHANNEL_ID、LINE_CHANNEL_SECRET 或新 LINE Callback URL。Worker 只接受固定的 forKOC 回傳網址，兩邊登入 session 分開、KOC 管理員另行白名單限制。KOC 不需要 LINE 登入。PDF_RETENTION_SECONDS 預設86400秒。無永久資料庫或管理員密碼。重啟清除暫存及登入狀態。禁止將真實資料、憑證或請求內容寫入 GitHub 或存取日誌。

## 填寫連結與郵遞區號
新連結有效48小時，管理員可在清單內複製現有連結或重新產生。重新產生後舊連結立即失效，原合作案件及金額不變；已送出案件不可重開。未填寫的失效案件暫留7天，之後自動清除；已填寫資料仍依 PDF_RETENTION_SECONDS 清除。連結與案件僅存於記憶體，服務重啟會全部清除。個人及公司均須填寫通訊地址郵遞區號（3、5或6碼），自動帶入匯款同意書。
