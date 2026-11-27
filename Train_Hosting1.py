import os
import re
import json
import time
import shutil
import zipfile
import threading
import subprocess
from pathlib import Path
from urllib.parse import unquote
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

# الإعدادات الأساسية
MAX_FILE_BYTES = 1024 * 1024 * 1024  # 1 جيجابايت
HOST = os.getenv("WEB_HOST", "0.0.0.0").strip()
PORT = int(os.getenv("PORT", os.getenv("WEB_PORT", "5000")).strip())

BASE_DIR = Path(os.path.expanduser(os.getenv("WA_PROJECTS_DIR", "~/wa_server_projects")))
BASE_DIR.mkdir(parents=True, exist_ok=True)

ACTIVE_BOTS: dict[str, dict] = {}
AUTO_RESTART: set[str] = set()
LOCK = threading.RLock()
PUBLIC_URL: str | None = None
TUNNEL_PROC: subprocess.Popen | None = None

ENTRY_FILES = ["index.js", "bot.js", "main.js", "app.js", "server.js"]

# واجهة الـ HTML المدمجة
HTML_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>لوحة إدارة المشاريع</title>
  <style>
    * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
    body { margin: 0; background: #0f172a; color: #e2e8f0; padding: 16px; }
    .container { max-width: 920px; margin: 0 auto; }
    .header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 16px; margin-bottom: 16px; }
    .stats { display: flex; flex-wrap: wrap; gap: 10px; font-size: 13px; color: #cbd5e1; }
    .badge { background: #0f172a; border: 1px solid #334155; padding: 6px 10px; border-radius: 8px; }
    .notice { background: #1d4ed8; color: #fff; padding: 12px 14px; border-radius: 10px; margin-bottom: 16px; }
    .notice.error { background: #991b1b; }
    .public-box { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; background: #0f172a; border: 1px solid #0284c7; padding: 10px 12px; border-radius: 10px; margin-bottom: 16px; }
    .public-link { color: #38bdf8; font-weight: 600; word-break: break-all; text-decoration: none; }
    .upload-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
    input[type="file"], input[type="text"], input[type="url"] {
      background: #0f172a; color: #e2e8f0; border: 1px solid #475569;
      border-radius: 8px; padding: 8px 10px;
    }
    button { cursor: pointer; border: none; border-radius: 8px; padding: 8px 12px; font-weight: 600; font-size: 13px; }
    .btn-primary { background: #2563eb; color: #fff; }
    .btn-green { background: #16a34a; color: #fff; }
    .btn-red { background: #dc2626; color: #fff; }
    .btn-gray { background: #475569; color: #fff; }
    .btn-amber { background: #d97706; color: #fff; }
    .project-top { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
    .status-on { color: #4ade80; font-weight: bold; }
    .status-off { color: #94a3b8; }
    .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; align-items: center; }
    .pair-form { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
    .code-box { margin-top: 10px; background: #0f172a; border: 1px dashed #38bdf8; color: #7dd3fc; padding: 10px; border-radius: 8px; font-size: 15px; }
    pre { background: #020617; color: #cbd5e1; padding: 12px; border-radius: 10px; overflow-x: auto; max-height: 360px; white-space: pre-wrap; word-break: break-word; font-size: 12px; }
  </style>
</head>
<body>
<div class="container">
  <div class="header">
    <h2>🌐 لوحة إدارة المشاريع (بدون Flask)</h2>
    <div class="stats">
      <span class="badge" id="stat-ram">الذاكرة: --</span>
      <span class="badge" id="stat-cpu">الأنوية: --</span>
      <span class="badge" id="stat-active">النشطة: --</span>
      <button class="btn-gray" type="button" onclick="refreshAll()">🔄 تحديث</button>
    </div>
  </div>

  <div class="public-box" id="public-box" style="display:none;">
    <div>
      <span>🌍 رابط الدخول للجميع: </span>
      <a class="public-link" id="public-url" href="#" target="_blank" rel="noopener"></a>
    </div>
    <button class="btn-primary" type="button" onclick="copyPublicUrl()">📋 نسخ الرابط</button>
  </div>

  <div id="notice-box" class="notice" style="display:none;"></div>

  <div class="card">
    <h3>رفع مشروع جديد (.zip حتى 1 جيجابايت)</h3>
    <form class="upload-form" id="upload-form" onsubmit="handleUpload(event)">
      <input type="file" id="zip-input" accept=".zip" required>
      <button class="btn-primary" type="submit">⬆️ رفع وفك الضغط</button>
    </form>
  </div>

  <div class="card" id="code-card" style="display:none;">
    <h3 id="code-title">🔑 كود الربط</h3>
    <div class="code-box" id="code-value"></div>
  </div>

  <div class="card" id="logs-card" style="display:none;">
    <h3 id="logs-title">📜 السجل</h3>
    <pre id="logs-content"></pre>
  </div>

  <div id="projects-list">
    <div class="card">جاري تحميل المشاريع...</div>
  </div>
</div>

<script>
const API_BASE = window.location.origin.startsWith("http") ? window.location.origin : "http://127.0.0.1:5000";

function escapeHtml(str) {
  return String(str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function showNotice(msg, isError = false) {
  const box = document.getElementById("notice-box");
  if (!msg) { box.style.display = "none"; return; }
  box.textContent = msg;
  box.classList.toggle("error", Boolean(isError));
  box.style.display = "block";
}

function renderPublicUrl(url) {
  const box = document.getElementById("public-box");
  const link = document.getElementById("public-url");
  if (!url) { box.style.display = "none"; return; }
  link.href = url;
  link.textContent = url;
  box.style.display = "flex";
}

function copyPublicUrl() {
  const url = document.getElementById("public-url")?.textContent || "";
  if (!url) return;
  navigator.clipboard?.writeText(url).then(() => showNotice("✅ تم نسخ الرابط العام."));
}

function showCode(name, code) {
  document.getElementById("code-title").textContent = "🔑 كود الربط لـ " + name;
  document.getElementById("code-value").textContent = code || "لا يوجد كود ربط متاح حالياً.";
  document.getElementById("code-card").style.display = "block";
}

function showLogs(name, text) {
  document.getElementById("logs-title").textContent = "📜 سجل " + name;
  document.getElementById("logs-content").textContent = text || "السجل فارغ.";
  document.getElementById("logs-card").style.display = "block";
}

async function refreshAll() {
  try {
    const res = await fetch(API_BASE + "/api/status", { cache: "no-store" });
    const data = await res.json();

    renderPublicUrl(data.public_url || (window.location.hostname !== "127.0.0.1" && window.location.hostname !== "localhost" ? window.location.origin : ""));
    document.getElementById("stat-ram").textContent = "الذاكرة: " + data.ram;
    document.getElementById("stat-cpu").textContent = "الأنوية: " + data.cpu;
    const activeSet = new Set(data.active_bots || []);
    const autoSet = new Set(data.auto_restart || []);
    document.getElementById("stat-active").textContent = "النشطة: " + activeSet.size;

    const projects = data.projects || [];
    const listEl = document.getElementById("projects-list");
    if (!projects.length) {
      listEl.innerHTML = '<div class="card">لا توجد مشاريع مرفوعة بعد.</div>';
      return;
    }

    listEl.innerHTML = projects.map(name => {
      const running = activeSet.has(name);
      const isAuto = autoSet.has(name);
      const safeName = encodeURIComponent(name);
      const dispName = escapeHtml(name);
      const jsName = JSON.stringify(name);
      return `
        <div class="card">
          <div class="project-top">
            <div>
              <strong>${dispName}</strong>
              <span class="${running ? "status-on" : "status-off"}">${running ? "• يعمل" : "• متوقف"}</span>
            </div>
            <span class="badge">تلقائي: ${isAuto ? "مفعل" : "متوقف"}</span>
          </div>

          <div class="actions">
            ${running
              ? `<button class="btn-red" onclick='postAction("/api/stop/${safeName}", ${jsName})'>⏹ إيقاف</button>`
              : `<button class="btn-green" onclick='postAction("/api/run/${safeName}", ${jsName})'>▶️ تشغيل</button>`
            }
            <button class="btn-primary" onclick='fetchCode("${safeName}", ${jsName})'>🔑 الكود</button>
            <button class="btn-gray" onclick='fetchLogs("${safeName}", ${jsName})'>📜 اللوجس</button>
            <button class="btn-gray" onclick='postAction("/api/auto/${safeName}", ${jsName})'>🔁 تلقائي</button>
            <button class="btn-amber" onclick='postAction("/api/wipe/${safeName}", ${jsName})'>🧹 مسح جلسة</button>
            <button class="btn-red" onclick='deleteProject("${safeName}", ${jsName})'>🗑 حذف</button>
          </div>

          <form class="pair-form" onsubmit='pairProject(event, "${safeName}", ${jsName})'>
            <input type="text" id="phone-${safeName}" placeholder="رقم الهاتف (مثال: 966501234567)" required>
            <button class="btn-primary" type="submit">📱 ربط برقم واستخراج الكود</button>
          </form>
        </div>
      `;
    }).join("");
  } catch (err) {
    showNotice("⚠️ تعذر الاتصال بالسيرفر المحلي.", true);
  }
}

async function handleUpload(e) {
  e.preventDefault();
  const input = document.getElementById("zip-input");
  if (!input.files || !input.files.length) return;
  const file = input.files[0];

  showNotice("⏳ جاري رفع الملف وفك الضغط (قد يستغرق وقتاً للملفات الكبيرة)...");
  try {
    const res = await fetch(API_BASE + "/api/upload", {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Filename": encodeURIComponent(file.name)
      },
      body: file
    });
    const data = await res.json();
    showNotice(data.message, !data.ok);
    input.value = "";
    await refreshAll();
  } catch (err) {
    showNotice("❌ فشل رفع الملف: " + err.message, true);
  }
}

async function postAction(path, name) {
  try {
    const res = await fetch(API_BASE + path, { method: "POST" });
    const data = await res.json();
    showNotice(data.message, !data.ok);
    await refreshAll();
  } catch (err) {
    showNotice("❌ خطأ: " + err.message, true);
  }
}

async function pairProject(e, safeName, name) {
  e.preventDefault();
  const phone = (document.getElementById("phone-" + safeName)?.value || "").trim();
  if (!phone) return;

  showNotice("📲 جاري طلب كود الربط للرقم " + phone + "...");
  try {
    const res = await fetch(API_BASE + "/api/pair/" + safeName, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone })
    });
    const data = await res.json();
    showNotice(data.message, !data.ok);
    showCode(name, data.code || "الكود لم يظهر بعد، راجع السجل.");
    await refreshAll();
  } catch (err) {
    showNotice("❌ خطأ أثناء الربط: " + err.message, true);
  }
}

async function fetchCode(safeName, name) {
  try {
    const res = await fetch(API_BASE + "/api/code/" + safeName);
    const data = await res.json();
    showCode(name, data.code);
  } catch (err) {
    showNotice("❌ خطأ في جلب الكود.", true);
  }
}

async function fetchLogs(safeName, name) {
  try {
    const res = await fetch(API_BASE + "/api/logs/" + safeName);
    const data = await res.json();
    showLogs(name, data.logs);
  } catch (err) {
    showNotice("❌ خطأ في جلب السجل.", true);
  }
}

async function deleteProject(safeName, name) {
  if (!confirm("حذف المشروع " + name + " نهائياً؟")) return;
  await postAction("/api/delete/" + safeName, name);
}

refreshAll();
setInterval(refreshAll, 15000);
</script>
</body>
</html>"""


def clean_name(raw: str) -> str:
    s = "_".join(raw.strip().split())
    s = "".join(ch for ch in s if ch.isalnum() or ch in ("_", "-")).strip("_-")
    return s or "wa_bot"


def list_bots() -> list[str]:
    return sorted(p.name for p in BASE_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))


def find_entry(project_dir: Path) -> Path | None:
    for fname in ENTRY_FILES:
        f = project_dir / fname
        if f.is_file():
            return f
    for sub in project_dir.iterdir():
        if sub.is_dir() and sub.name not in ("node_modules", "session", "sessions", "auth"):
            for fname in ENTRY_FILES:
                f = sub / fname
                if f.is_file():
                    return f
    return None


def bot_workdir(name: str) -> Path | None:
    p = BASE_DIR / name
    if not p.is_dir():
        return None
    entry = find_entry(p)
    return entry.parent if entry else p


def close_log(info: dict) -> None:
    fh = info.get("log")
    if fh:
        try:
            fh.close()
        except Exception:
            pass


def strip_ansi(text: str) -> str:
    return re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", text)


def read_logs(name: str, limit: int = 6000) -> str:
    wd = bot_workdir(name)
    if not wd:
        return "المشروع غير موجود."
    lf = wd / "bot.log"
    if not lf.exists():
        return "لا يوجد سجل (bot.log) بعد."
    try:
        txt = strip_ansi(lf.read_text(encoding="utf-8", errors="replace")).strip()
        if not txt:
            return "السجل فارغ حالياً."
        if len(txt) > limit:
            txt = "... (تم اقتطاع الأقدم) ...\n" + txt[-limit:]
        return txt
    except Exception as e:
        return f"خطأ في قراءة السجل: {e}"


def fmt_code(raw: str) -> str:
    c = re.sub(r"[^A-Z0-9]", "", raw.upper())
    return f"{c[:4]}-{c[4:]}" if len(c) == 8 else raw.strip().upper()


def get_pairing_code(name: str) -> str | None:
    wd = bot_workdir(name)
    if not wd:
        return None
    cf = wd / "pairing_code.txt"
    if cf.exists():
        val = cf.read_text(encoding="utf-8", errors="ignore").strip()
        if val:
            return fmt_code(val)
    logs = read_logs(name, limit=4000)
    m = re.findall(r"PAIRING_CODE:\s*([A-Z0-9]{4}-?[A-Z0-9]{4})", logs, flags=re.IGNORECASE)
    return fmt_code(m[-1]) if m else None


def is_connected(name: str) -> bool:
    wd = bot_workdir(name)
    if not wd:
        return False
    sf = wd / "status.txt"
    if sf.exists() and sf.read_text(encoding="utf-8", errors="ignore").strip().lower() == "connected":
        return True
    return "WHATSAPP_CONNECTED" in read_logs(name, limit=3000)


def reap_processes(restart_enabled: bool = True) -> None:
    with LOCK:
        ended = [
            name for name, info in ACTIVE_BOTS.items()
            if info.get("proc") is None or info["proc"].poll() is not None
        ]
        for name in ended:
            info = ACTIVE_BOTS.pop(name)
            manual_stop = bool(info.get("manual_stop", False))
            saved_phone = info.get("phone")
            close_log(info)
            if restart_enabled and (not manual_stop) and (name in AUTO_RESTART):
                start_bot_proc(name, phone=saved_phone, wait_code=False)


def stop_bot_proc(name: str) -> tuple[bool, str]:
    reap_processes(restart_enabled=False)
    with LOCK:
        info = ACTIVE_BOTS.get(name)
        if not info:
            return False, f"المشروع {name} متوقف بالفعل."
        info["manual_stop"] = True
        proc = info.get("proc")
        try:
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            close_log(info)
            ACTIVE_BOTS.pop(name, None)
            return True, f"🛑 تم إيقاف {name}."
        except Exception as e:
            close_log(info)
            ACTIVE_BOTS.pop(name, None)
            return False, f"❌ خطأ أثناء الإيقاف: {e}"


def start_bot_proc(name: str, phone: str | None = None, wait_code: bool = False) -> tuple[bool, str, str | None]:
    reap_processes(restart_enabled=False)
    with LOCK:
        if name in ACTIVE_BOTS:
            if not phone:
                return False, f"⚠️ المشروع {name} يعمل بالفعل.", get_pairing_code(name)
            stop_bot_proc(name)

        proj_dir = BASE_DIR / name
        if not proj_dir.is_dir():
            return False, f"❌ المشروع {name} غير موجود.", None

        entry = find_entry(proj_dir)
        if not entry:
            return False, f"❌ لم يُعثر على ملف تشغيل (index.js / bot.js) داخل {name}.", None

        wd = entry.parent
        if phone:
            old_code = wd / "pairing_code.txt"
            if old_code.exists():
                old_code.unlink(missing_ok=True)

        log_path = wd / "bot.log"
        mode = "a" if log_path.exists() and not phone else "w"
        log_fh = open(log_path, mode, encoding="utf-8")

        try:
            pkg_json = wd / "package.json"
            mods = wd / "node_modules"
            if pkg_json.exists() and not mods.exists():
                subprocess.run(
                    ["npm", "install", "--no-audit", "--no-fund", "--prefer-offline"],
                    cwd=str(wd), stdout=log_fh, stderr=subprocess.STDOUT, timeout=300, check=False
                )

            env = os.environ.copy()
            env.setdefault("NODE_ENV", "production")
            if "--max-old-space-size" not in env.get("NODE_OPTIONS", ""):
                env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + " --max-old-space-size=512").strip()

            if phone:
                for key in ("PHONE_NUMBER", "PAIRING_NUMBER", "NUMBER", "BOT_NUMBER"):
                    env[key] = phone

            cmd = ["node", str(entry)] + ([phone] if phone else [])
            proc = subprocess.Popen(
                cmd, cwd=str(wd), stdin=subprocess.PIPE, stdout=log_fh, stderr=subprocess.STDOUT,
                env=env, start_new_session=True
            )

            if phone and proc.stdin:
                try:
                    proc.stdin.write((phone + "\n").encode("utf-8"))
                    proc.stdin.flush()
                except Exception:
                    pass

            ACTIVE_BOTS[name] = {"proc": proc, "log": log_fh, "phone": phone, "manual_stop": False}

            code = None
            if wait_code:
                for _ in range(15):
                    time.sleep(0.8)
                    code = get_pairing_code(name)
                    if code or proc.poll() is not None:
                        break

            return True, f"✅ تم تشغيل {name} (PID: {proc.pid}).", code
        except FileNotFoundError:
            log_fh.close()
            return False, "❌ أمر node غير مثبت على النظام.", None
        except Exception as e:
            log_fh.close()
            return False, f"❌ فشل تشغيل {name}: {e}", None


def wipe_session(name: str) -> tuple[bool, str]:
    wd = bot_workdir(name)
    if not wd:
        return False, f"❌ المشروع {name} غير موجود."
    if name in ACTIVE_BOTS:
        stop_bot_proc(name)

    dir_keys = ("session", "sessions", "auth", "auth_info", "baileys", ".wwebjs_auth", ".wwebjs_cache", "creds")
    file_names = ("creds.json", "session.json", "auth_info.json", "baileys_store.json", "pairing_code.txt", "status.txt")
    removed = []

    try:
        for root in {BASE_DIR / name, wd}:
            if not root.exists():
                continue
            for item in list(root.iterdir()):
                if item.name == "node_modules":
                    continue
                low = item.name.lower()
                if item.is_dir() and any(k in low for k in dir_keys):
                    shutil.rmtree(item, ignore_errors=True)
                    removed.append(item.name + "/")
                elif item.is_file() and (
                    low in file_names or low.startswith(("pre-key-", "session-", "sender-key-", "app-state-sync-"))
                ):
                    item.unlink(missing_ok=True)
                    removed.append(item.name)

        if removed:
            return True, f"🧹 تم مسح جلسة {name}."
        return True, f"ℹ️ لا توجد جلسة سابقة في {name}."
    except Exception as e:
        return False, f"❌ تعذر مسح الجلسة: {e}"


def safe_unzip(zip_file: Path, target_dir: Path) -> None:
    root_resolved = target_dir.resolve()
    with zipfile.ZipFile(zip_file, "r") as zf:
        for info in zf.infolist():
            dst = (target_dir / info.filename).resolve()
            if dst != root_resolved and not str(dst).startswith(str(root_resolved) + os.sep):
                raise ValueError(f"مسار غير مسموح: {info.filename}")
        zf.extractall(target_dir)


def ram_stats() -> str:
    mem = Path("/proc/meminfo")
    if not mem.exists():
        return "غير متاح"
    try:
        vals = {}
        for line in mem.read_text(encoding="utf-8").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                vals[k.strip()] = int(re.sub(r"\D", "", v) or "0")
        tot = vals.get("MemTotal", 0) / 1024.0
        av = vals.get("MemAvailable", 0) / 1024.0
        if tot > 0:
            return f"{tot - av:.0f} MB / {tot:.0f} MB"
    except Exception:
        pass
    return "غير متاح"


def detect_env_public_url() -> str | None:
    for key in ("PUBLIC_URL", "RENDER_EXTERNAL_URL"):
        val = os.getenv(key, "").strip().rstrip("/")
        if val.startswith("http"):
            return val
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip().rstrip("/")
    if domain:
        return domain if domain.startswith("http") else f"https://{domain}"
    return None


def start_public_tunnel(port: int) -> None:
    global PUBLIC_URL, TUNNEL_PROC

    env_url = detect_env_public_url()
    if env_url:
        PUBLIC_URL = env_url
        print(f"🌍 Public URL: {PUBLIC_URL}")
        return

    candidates: list[list[str]] = []
    if shutil.which("cloudflared"):
        candidates.append(["cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"])
    if shutil.which("npx"):
        candidates.append(["npx", "--yes", "localtunnel", "--port", str(port)])

    url_pattern = re.compile(r"https://[A-Za-z0-9.-]+\.(?:trycloudflare\.com|loca\.lt)")

    for cmd in candidates:
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        except Exception:
            continue

        found_url: str | None = None
        deadline = time.time() + 20.0
        if proc.stdout:
            import select
            while time.time() < deadline and proc.poll() is None:
                ready, _, _ = select.select([proc.stdout], [], [], 0.5)
                if ready:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    m = url_pattern.search(line)
                    if m:
                        found_url = m.group(0)
                        break

        if found_url:
            PUBLIC_URL = found_url
            TUNNEL_PROC = proc
            print(f"🌍 Public URL (للجميع): {PUBLIC_URL}")

            def _drain_tunnel(p: subprocess.Popen):
                try:
                    if p.stdout:
                        for _ in p.stdout:
                            pass
                except Exception:
                    pass

            threading.Thread(target=_drain_tunnel, args=(proc,), daemon=True).start()
            return
        else:
            try:
                proc.terminate()
            except Exception:
                pass

    print("⚠️ لم يتم العثور على cloudflared أو localtunnel؛ الدخول متاح عبر الشبكة المحلية/المنفذ المباشر فقط.")


class PanelHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # تقليل الضوضاء في الطرفية

    def send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")

    def send_json(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, html: str, status: int = 200):
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_cors()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]

        if path == "/" or path == "/index.html":
            self.send_html(HTML_PAGE)
            return

        if path == "/api/status":
            reap_processes()
            with LOCK:
                active = [k for k, v in ACTIVE_BOTS.items() if v["proc"].poll() is None]
            self.send_json({
                "ram": ram_stats(),
                "cpu": os.cpu_count() or 1,
                "active_bots": active,
                "auto_restart": list(AUTO_RESTART),
                "projects": list_bots(),
                "public_url": PUBLIC_URL or "",
            })
            return

        if path.startswith("/api/code/"):
            name = clean_name(unquote(path.split("/api/code/", 1)[1]))
            if is_connected(name):
                self.send_json({"ok": True, "code": f"✅ {name} متصل بالفعل."})
            else:
                code = get_pairing_code(name) or "لا يوجد كود ربط متاح حالياً."
                self.send_json({"ok": True, "code": code})
            return

        if path.startswith("/api/logs/"):
            name = clean_name(unquote(path.split("/api/logs/", 1)[1]))
            self.send_json({"ok": True, "logs": read_logs(name)})
            return

        self.send_json({"ok": False, "message": "Not Found"}, 404)

    def do_POST(self):
        path = self.path.split("?", 1)[0]

        if path == "/api/upload":
            content_len = int(self.headers.get("Content-Length", "0"))
            if content_len <= 0 or content_len > MAX_FILE_BYTES:
                self.send_json({"ok": False, "message": "❌ حجم الملف غير صالح أو يتجاوز 1 جيجابايت."}, 400)
                return

            raw_filename = unquote(self.headers.get("X-Filename", "project.zip"))
            if not raw_filename.lower().endswith(".zip"):
                self.send_json({"ok": False, "message": "❌ يجب رفع ملف بصيغة .zip فقط."}, 400)
                return

            name = clean_name(Path(raw_filename).stem)
            if name in ACTIVE_BOTS:
                stop_bot_proc(name)

            proj_dir = BASE_DIR / name
            tmp_zip = BASE_DIR / f"__tmp_{name}.zip"

            try:
                remaining = content_len
                with open(tmp_zip, "wb") as out_f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        out_f.write(chunk)
                        remaining -= len(chunk)

                if proj_dir.exists():
                    shutil.rmtree(proj_dir)
                proj_dir.mkdir(parents=True, exist_ok=True)
                safe_unzip(tmp_zip, proj_dir)
                self.send_json({"ok": True, "message": f"✅ تم رفع وفك ضغط {name} بنجاح."})
            except zipfile.BadZipFile:
                self.send_json({"ok": False, "message": "❌ ملف ZIP تالف."}, 400)
            except Exception as e:
                self.send_json({"ok": False, "message": f"❌ خطأ: {e}"}, 500)
            finally:
                tmp_zip.unlink(missing_ok=True)
            return

        if path.startswith("/api/run/"):
            name = clean_name(unquote(path.split("/api/run/", 1)[1]))
            ok, msg, _ = start_bot_proc(name, wait_code=False)
            self.send_json({"ok": ok, "message": msg})
            return

        if path.startswith("/api/stop/"):
            name = clean_name(unquote(path.split("/api/stop/", 1)[1]))
            ok, msg = stop_bot_proc(name)
            self.send_json({"ok": ok, "message": msg})
            return

        if path.startswith("/api/auto/"):
            name = clean_name(unquote(path.split("/api/auto/", 1)[1]))
            if name in AUTO_RESTART:
                AUTO_RESTART.remove(name)
                msg = f"⏸ تم إيقاف التشغيل التلقائي لـ {name}."
            else:
                AUTO_RESTART.add(name)
                msg = f"🔁 تم تفعيل التشغيل التلقائي لـ {name}."
            self.send_json({"ok": True, "message": msg})
            return

        if path.startswith("/api/wipe/"):
            name = clean_name(unquote(path.split("/api/wipe/", 1)[1]))
            ok, msg = wipe_session(name)
            self.send_json({"ok": ok, "message": msg})
            return

        if path.startswith("/api/delete/"):
            name = clean_name(unquote(path.split("/api/delete/", 1)[1]))
            stop_bot_proc(name)
            AUTO_RESTART.discard(name)
            p = BASE_DIR / name
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
            self.send_json({"ok": True, "message": f"🗑 تم حذف {name}."})
            return

        if path.startswith("/api/pair/"):
            name = clean_name(unquote(path.split("/api/pair/", 1)[1]))
            content_len = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_len).decode("utf-8", errors="ignore")
            try:
                phone = re.sub(r"\D", "", json.loads(raw_body).get("phone", ""))
            except Exception:
                phone = ""
            if len(phone) < 8 or len(phone) > 16:
                self.send_json({"ok": False, "message": "❌ رقم الهاتف غير صالح."}, 400)
                return
            ok, msg, code = start_bot_proc(name, phone=phone, wait_code=True)
            self.send_json({"ok": ok, "message": msg, "code": code})
            return

        self.send_json({"ok": False, "message": "Not Found"}, 404)


def watchdog_loop() -> None:
    while True:
        time.sleep(10)
        try:
            reap_processes(restart_enabled=True)
        except Exception:
            pass


if __name__ == "__main__":
    threading.Thread(target=watchdog_loop, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), PanelHandler)
    print(f"✅ Local Server running on http://127.0.0.1:{PORT}")
    threading.Thread(target=start_public_tunnel, args=(PORT,), daemon=True).start()
    server.serve_forever()
