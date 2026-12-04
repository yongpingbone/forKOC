# forKOC 2027
個人／經紀公司建檔、手機簽署、三份原版 PDF 匯出。

## 部署
單一 Python 程序，設定 LINE_ADMIN_USER_IDS（原 LINE Login channel 的授權管理員 user ID，逗號分隔）及 PUBLIC_BASE_URL=https://koc.beybey.app。LINE 登入共用 Liaoliao-open Worker 的既有 /auth/callback，須先將該專案 forkoc-sso 分支的 broker 更新部署。VPS 不須 LINE_CHANNEL_ID、LINE_CHANNEL_SECRET 或新 LINE Callback URL。Worker 只接受固定的 forKOC 回傳網址，兩邊登入 session 分開、KOC 管理員另行白名單限制。KOC 不需要 LINE 登入。PDF_RETENTION_SECONDS 預設86400秒。無永久資料庫或管理員密碼。重啟清除暫存及登入狀態。禁止將真實資料、憑證或請求內容寫入 GitHub 或存取日誌。
