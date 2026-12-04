# forKOC 2027
個人／經紀公司建檔、手機簽署、三份原版 PDF 匯出。

## 部署
單一 Python 程序，設定 LINE_CHANNEL_ID、LINE_CHANNEL_SECRET、LINE_ADMIN_USER_IDS（同一 LINE Login channel 的授權管理員 user ID，逗號分隔）及 PUBLIC_BASE_URL（固定 HTTPS 網址，不含路徑）。LINE Developers Console 的 callback URL 必須為 PUBLIC_BASE_URL/auth/line/callback。未設定時管理後台拒絕登入；KOC 不需要 LINE 登入。PDF_RETENTION_SECONDS 預設86400秒。無永久資料庫、磁碟掛載或管理員密碼。重啟會清除暫存及登入狀態；管理員須及時下載。禁止將真實資料、憑證或請求內容寫入 GitHub 或存取日誌。財務下載後依原始個資告知事項保存。
