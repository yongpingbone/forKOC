# forKOC 2027
個人／經紀公司建檔、手機簽署、三份原版 PDF 匯出。

## 部署
單一 Python 程序，設定 LINE_CHANNEL_ID、LINE_CHANNEL_SECRET、LINE_ADMIN_USER_IDS（原 LINE Login channel 的授權管理員 user ID，逗號分隔）及 PUBLIC_BASE_URL=https://koc.beybey.app。沿用原 LINE Login APP，保留既有聊聊 callback，另註冊 https://koc.beybey.app/auth/line/callback。forKOC 直接使用 LINE OAuth，無須聊聊 Worker 轉接。KOC 不需要 LINE 登入。PDF_RETENTION_SECONDS 預設86400秒。無永久資料庫或管理員密碼。重啟清除暫存及登入狀態。禁止將真實資料、憑證或請求內容寫入 GitHub 或存取日誌。

## 填寫連結與郵遞區號
新連結有效48小時，管理員可在清單內複製現有連結或重新產生。重新產生後舊連結立即失效，原合作案件及金額不變；已送出案件不可重開。未填寫的失效案件暫留7天，之後自動清除；已填寫資料仍依 PDF_RETENTION_SECONDS 清除。連結與案件僅存於記憶體，服務重啟會全部清除。個人及公司均須填寫通訊地址郵遞區號（3、5或6碼），自動帶入匯款同意書。

## 管理員邀請
LINE_ADMIN_USER_IDS 保留為最高管理員；登入 /admin 後可建立24小時一次性邀請、撤銷未使用邀請及一般管理員。一般管理員可存取全部合作案件及文件，但不能管理權限。預設僅在 data/admin-access.sqlite3 保存授權帳號雜湊、同事名稱、邀請雜湊及有效期限；可用 LINE_ADMIN_ACCESS_DB 指定持久化檔案。檔案不得提交 Git。部署更新需要重啟，會清空原有記憶體合作案件，請先完成下載及處理未填寫連結。停用反向代理及伺服器對邀請 URL 查詢字串的記錄。測試請執行 python test_sso.py 及 python test_workflow.py。
