from fastapi import FastAPI, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
import PyPDF2
import requests
import database
from database import SessionLocal, Profile
from dotenv import load_dotenv
import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from apscheduler.schedulers.background import BackgroundScheduler
from datetime import datetime, timezone

load_dotenv()

app = FastAPI(title="Career Agent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Skill vocabulary (50+ keywords) ──────────────────────────────────────────
ALL_SKILLS = [
    # Web / Frontend
    "react", "React", "TypeScript", "GraphQL", "Node.js",
    "vue", "angular", "svelte", "next.js", "html", "css", "javascript",
    # Backend
    "python", "FastAPI", "django", "flask", "java", "Spring Boot",
    "Microservices", "rest api", "graphql", "grpc", "gRPC",
    # ML / AI
    "machine learning", "deep learning", "nlp", "HuggingFace", "PyTorch",
    "tensorflow", "scikit-learn", "pandas", "numpy",
    # Cloud / DevOps
    "aws", "gcp", "azure", "Docker", "kubernetes", "CI/CD",
    "terraform", "ansible", "linux",
    # Data
    "data", "spark", "Spark", "Akka", "sql", "postgresql", "mongodb",
    # Mobile
    "mobile", "react native", "Swift", "Xcode", "android", "Kotlin",
    "Jetpack Compose",
    # Specialties
    "blockchain", "Solidity", "Web3.js", "security", "OWASP",
    "Pentest tools", "RTOS", "Systems programming", "WebAssembly",
    # Domain keywords
    "backend", "frontend", "fullstack", "cloud", "devops",
    "company", "return",
]

# ─── Startup signals ───────────────────────────────────────────────────────────
STARTUP_SIGNALS = [
    "startup", "seed", "series a", "series b", "venture", "vc-backed",
    "early stage", "founded 20", "founded in 20", "small team", "fast-paced",
    "growth stage", "stealth", "yc", "y combinator", "techstars",
    "product-led", "remote-first", "fully remote", "async",
    "equity", "stock options", "esop",
    "disrupting", "rethinking", "reimagining",
    "10x", "move fast", "wear many hats", "generalist",
]

# ─── Skill-gap rules ───────────────────────────────────────────────────────────
GAP_RULES = {
    "react":       ("TypeScript", "master TypeScript for modern React stacks"),
    "React":       ("TypeScript", "master TypeScript for modern React stacks"),
    "python":      ("Docker", "containerise your Python apps with Docker"),
    "FastAPI":     ("Docker", "containerise your FastAPI service"),
    "django":      ("postgresql", "swap SQLite → PostgreSQL for production"),
    "machine learning": ("Docker",  "package your ML models in Docker for prod"),
    "deep learning":    ("AWS",     "learn cloud GPU deployment on AWS/GCP"),
    "HuggingFace": ("AWS",          "deploy HuggingFace models on SageMaker / GCP"),
    "aws":         ("terraform",    "manage infra-as-code with Terraform"),
    "gcp":         ("kubernetes",   "orchestrate containers on GKE"),
    "azure":       ("CI/CD",        "set up Azure DevOps pipelines"),
    "Docker":      ("kubernetes",   "graduate to Kubernetes for orchestration"),
    "kubernetes":  ("helm",         "adopt Helm charts for reproducible k8s deploys"),
    "Node.js":     ("TypeScript",   "add TypeScript for type-safe Node.js"),
    "java":        ("Spring Boot",  "build production APIs with Spring Boot"),
    "Spring Boot": ("Docker",       "containerise your Spring Boot service"),
    "mobile":      ("CI/CD",        "add mobile CI/CD (Fastlane / Bitrise)"),
    "Swift":       ("Xcode",        "deepen Xcode & Instruments profiling"),
    "android":     ("Kotlin",       "migrate Java Android code to Kotlin"),
    "Kotlin":      ("Jetpack Compose", "adopt Jetpack Compose for modern UI"),
    "blockchain":  ("Solidity",     "master Solidity smart contract development"),
    "Solidity":    ("Web3.js",      "integrate dApps with Web3.js / ethers.js"),
    "data":        ("spark", "Spark", "scale data pipelines with Apache Spark"),
    "sql":         ("postgresql",   "move to PostgreSQL for production workloads"),
    "security":    ("OWASP",        "study OWASP Top 10 for web security"),
    "graphql":     ("TypeScript",   "use TypeScript + codegen for type-safe GraphQL"),
    "GraphQL":     ("TypeScript",   "use TypeScript + codegen for type-safe GraphQL"),
}


# ─── Helper: startup detection ─────────────────────────────────────────────────
def is_startup(company: str) -> bool:
    c = company.lower()
    return any(sig in c for sig in STARTUP_SIGNALS)


# ─── Helper: infer skill gaps ─────────────────────────────────────────────────
def infer_gaps(title: str, skills: list) -> list:
    gaps = []
    t = title.lower()
    for keyword, suggestions in GAP_RULES.items():
        if keyword.lower() in t or keyword.lower() in [s.lower() for s in skills]:
            if isinstance(suggestions, tuple):
                for s in suggestions:
                    if isinstance(s, str) and not any(s.lower() in sk.lower() for sk in skills):
                        gaps.append(s)
    return gaps[:2]  # max 2 gaps


# ─── Helper: explain match reasons ───────────────────────────────────────────
def explain_match(job: dict, skills: list, github_langs: list) -> dict:
    company     = job.get("company", "")
    skill_matches  = [s for s in skills if s.lower() in str(job).lower()]
    github_matches = [l for l in github_langs if l.lower() in str(job).lower()]
    all_matches    = list(set(skill_matches + github_matches))
    match_text     = ", ".join(all_matches) if all_matches else "general software skills"
    gaps           = infer_gaps(job.get("title", ""), skills)
    startup        = is_startup(company)
    github_hit     = len(github_matches) > 0
    return {
        "match_text": match_text,
        "gaps":       gaps,
        "startup":    startup,
        "github_hit": github_hit,
    }


# ─── Helper: score label ──────────────────────────────────────────────────────
def score_label(score: int, pct: int = None) -> str:
    s = min(score, 100)
    return f"{s}% Match"


# ─── Email sender ─────────────────────────────────────────────────────────────
def send_email(receiver: str, jobs: list, skills: list, github_langs: list):
    sender   = os.getenv("EMAIL_USER")
    password = os.getenv("EMAIL_PASS")
    if not sender or not password:
        print("Email credentials missing — skipping")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = "Your AI Career Agent — Job Matches Today"
    msg["From"]    = f"CareerScout AI <{sender}>"
    msg["To"]      = receiver

    cards = ""
    for j in jobs:
        info    = explain_match(j, skills, github_langs)
        badge   = score_label(j.get("score", 50))
        loc     = j.get("location", "Remote / Not Specified")

        startup_badge = ""
        if info["startup"]:
            startup_badge = '\n                <span style="background:#7c3aed;color:#fff;padding:2px 8px;border-radius:20px;\n                             font-size:11px;margin-left:6px;">Startup</span>'

        github_badge = ""
        if info["github_hit"]:
            github_badge = '\n                <span style="background:#0f766e;color:#fff;padding:2px 8px;border-radius:20px;\n                             font-size:11px;margin-left:6px;">GitHub Signal</span>'

        gap_block = ""
        if info["gaps"]:
            gap_block = (
                '\n                <div style="margin-top:8px;padding:7px 12px;background:rgba(251,191,36,0.08);\n'
                '                            border-left:3px solid #fbbf24;border-radius:4px;font-size:12px;color:#fde68a;">\n'
                '                  Skill gap to close: ' + ", ".join(info["gaps"]) +
                '\n                </div>'
            )

        cards += (
            '\n            <div style="background:#1e293b;border:1px solid #334155;border-radius:12px;\n'
            '                        padding:20px;margin-bottom:16px;">\n'
            '              <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:6px;">\n'
            '                <div>\n'
            '                  <div style="font-size:16px;font-weight:700;color:#f1f5f9;">\n'
            f'                    {j.get("title", "")}{startup_badge}{github_badge}\n'
            '                  </div>\n'
            '                  <div style="color:#94a3b8;font-size:13px;margin-top:3px;">\n'
            f'                    {j.get("company", "")} &nbsp;·&nbsp; {loc}\n'
            '                  </div>\n'
            '                </div>\n'
            f'                <span style="background:#312e81;color:#a5b4fc;padding:4px 12px;border-radius:20px;\n'
            f'                             font-size:12px;white-space:nowrap;">{badge}</span>\n'
            '              </div>\n'
            f'              <div style="margin-top:10px;font-size:13px;color:#cbd5e1;">\n'
            f'                <b style="color:#818cf8;">Why you match:</b> {info["match_text"]}\n'
            '              </div>\n'
            f'              {gap_block}\n'
            '              <div style="margin-top:14px;">\n'
            f'                <a href="{j.get("url", "#")}" target="_blank"\n'
            '                   style="background:linear-gradient(90deg,#6366f1,#8b5cf6);color:#fff;\n'
            '                          padding:9px 22px;border-radius:8px;text-decoration:none;\n'
            '                          font-size:13px;font-weight:600;display:inline-block;">\n'
            '                  Apply Now\n'
            '                </a>\n'
            '              </div>\n'
            '            </div>'
        )

    date_str = datetime.now().strftime("%B %d, %Y")
    skills_str = ", ".join(skills) if skills else "Not detected"
    langs_str  = ", ".join(github_langs) if github_langs else "Not detected"

    html = f"""
        <!DOCTYPE html>
        <html>
        <head><meta charset="utf-8"></head>
        <body style="margin:0;padding:0;background:#0f172a;font-family:sans-serif;">
          <div style="max-width:600px;margin:0 auto;padding:30px 20px;">

            <!-- Header -->
            <div style="text-align:center;margin-bottom:30px;">
              <h1 style="color:#818cf8;font-size:26px;margin:0;">CareerScout AI</h1>
              <p style="color:#64748b;font-size:13px;margin:6px 0 0;">
                Autonomous Career Intelligence · {date_str}
              </p>
            </div>

            <!-- Signal Summary -->
            <div style="background:#1e293b;border-radius:12px;padding:16px 20px;margin-bottom:24px;
                        border-left:4px solid #6366f1;">
              <div style="color:#a5b4fc;font-size:13px;font-weight:600;margin-bottom:6px;">
                Your Candidate Profile
              </div>
              <div style="color:#cbd5e1;font-size:12px;line-height:1.8;">
                <b>Detected Skills:</b> {skills_str}<br>
                <b>GitHub Languages:</b> {langs_str}
              </div>
            </div>

            <!-- Job Cards -->
            <div style="color:#94a3b8;font-size:13px;margin-bottom:14px;font-weight:600;
                        text-transform:uppercase;letter-spacing:0.05em;">
              Today's Top Matches
            </div>
            {cards}

            <!-- Footer -->
            <div style="text-align:center;margin-top:30px;padding-top:20px;
                        border-top:1px solid #1e293b;">
              <p style="color:#475569;font-size:11px;line-height:1.6;margin:0;">
                Your agent runs daily at <b style="color:#6366f1;">7:00 AM IST</b> and will email fresh results.<br>
                You don't need to do anything — the agent handles discovery automatically.<br><br>
                <a href="#" style="color:#475569;text-decoration:underline;">Unsubscribe</a>
              </p>
            </div>
          </div>
        </body>
        </html>
    """

    msg.attach(MIMEText(html, "html"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender, password)
            server.sendmail(sender, receiver, msg.as_string())
        print(f"Email sent to {receiver}")
    except Exception as e:
        print(f"Email failed for {receiver}: {e}")


# ─── GitHub analyser ──────────────────────────────────────────────────────────
def analyze_github(github_url: str) -> dict:
    try:
        username = github_url.rstrip("/").split("/")[-1]
        res  = requests.get(f"https://api.github.com/users/{username}/repos", timeout=10)
        data = res.json()
        if not isinstance(data, list):
            raise ValueError("Bad GitHub response")
        langs = []
        stars = 0
        for r in data:
            lang = r.get("language")
            if lang and lang.lower() not in [l.lower() for l in langs]:
                langs.append(lang)
            stars += r.get("stargazers_count", 0)
        return {"top_languages": langs[:5], "total_stars": stars}
    except Exception as e:
        print(f"GitHub analysis failed: {e}")
        return {"top_languages": [], "total_stars": 0}


# ─── Job sources ──────────────────────────────────────────────────────────────
def remotive_jobs(skills: list) -> list:
    """Remote jobs from Remotive API."""
    jobs = []
    query = "+".join(skills[:3]) if skills else "developer"
    try:
        res  = requests.get(f"https://remotive.com/api/remote-jobs?search={query}", timeout=10)
        data = res.json()
        for j in data.get("jobs", [])[:15]:
            jobs.append({
                "title":   j.get("title", ""),
                "company": j.get("company_name", ""),
                "location": j.get("candidate_required_location", "Remote"),
                "url":     j.get("url", ""),
                "source":  "remotive",
            })
    except Exception as e:
        print(f"Remotive failed: {e}")
    return jobs


def arbeitnow_jobs() -> list:
    """Jobs from Arbeitnow board."""
    try:
        res  = requests.get("https://www.arbeitnow.com/api/job-board-api", timeout=10)
        data = res.json()
        return [
            {
                "title":    j.get("title", ""),
                "company":  j.get("company_name", ""),
                "location": j.get("location", ""),
                "url":      j.get("url", ""),
                "source":   "arbeitnow",
            }
            for j in data.get("data", [])[:10]
        ]
    except Exception as e:
        print(f"Arbeitnow failed: {e}")
        return []


def jobicy_jobs() -> list:
    """Free remote jobs from Jobicy (no API key required)."""
    try:
        res  = requests.get(
            "https://jobicy.com/api/v2/remote-jobs?count=10&industry=engineering", timeout=10
        )
        data = res.json()
        return [
            {
                "title":    j.get("jobTitle", ""),
                "company":  j.get("companyName", ""),
                "location": j.get("jobGeo", "Remote"),
                "url":      j.get("url", ""),
                "source":   "jobicy",
            }
            for j in data.get("jobs", [])[:10]
        ]
    except Exception as e:
        print(f"Jobicy failed: {e}")
        return []


def jsearch_jobs(skills: list) -> list:
    """RapidAPI JSearch — skill-targeted, India-focused."""
    key = os.getenv("RAPID_API_KEY")
    if not key:
        return []
    headers = {
        "X-RapidAPI-Key":  key,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    query  = " ".join(skills[:3]) + " developer fresher intern"
    params = {"query": query, "page": "1", "num_pages": "1", "country": "in"}
    try:
        res  = requests.get(
            "https://jsearch.p.rapidapi.com/search",
            headers=headers, params=params, timeout=10
        )
        data = res.json()
        return [
            {
                "title":   j.get("job_title", ""),
                "company": j.get("employer_name", ""),
                "location": j.get("job_city", ""),
                "url":     j.get("job_apply_link", ""),
                "source":  "jsearch",
            }
            for j in data.get("data", [])[:10]
        ]
    except Exception as e:
        print(f"JSearch failed: {e}")
        return []


# ─── Skill extraction ─────────────────────────────────────────────────────────
def extract_skills(text: str) -> list:
    t = text.lower()
    return [s for s in ALL_SKILLS if s.lower() in t]


# ─── Deduplication ────────────────────────────────────────────────────────────
def deduplicate_jobs(jobs: list) -> list:
    seen   = set()
    unique = []
    for j in jobs:
        k = (j.get("title", "").lower(), j.get("company", "").lower())
        if k not in seen:
            seen.add(k)
            unique.append(j)
    return unique


# ─── Filter already-seen jobs ─────────────────────────────────────────────────
def filter_seen_jobs(jobs: list, sent_keys: list) -> list:
    """Remove jobs already delivered to this user."""
    sent_set = set(tuple(k) for k in (sent_keys or []))
    return [
        j for j in jobs
        if (j.get("title", "").lower(), j.get("company", "").lower()) not in sent_set
    ]


# ─── Ranking ──────────────────────────────────────────────────────────────────
def rank_jobs(jobs: list, skills: list, github_langs: list) -> list:
    ranked = []
    for j in jobs:
        score = 0
        text  = str(j).lower()
        # Skill match
        score += sum(2 for s in skills if s.lower() in text)
        # GitHub language match
        score += sum(3 for l in github_langs if l.lower() in text)
        # Fresher / intern / graduate boost
        c = j.get("company", "").lower()
        if any(w in text for w in ["intern", "fresher", "graduate"]):
            score += 4
        # Startup boost
        if is_startup(c):
            score += 2
        # Remote boost
        loc = j.get("location", "").lower()
        if any(w in loc for w in ["remote", "work from home"]):
            score += 1
        # JSearch (India-targeted) source boost
        if j.get("source") == "jsearch":
            score += 2
        j["score"] = score
        ranked.append(j)
    return sorted(ranked, key=lambda x: x["score"], reverse=True)


# ─── Daily scheduled runner ────────────────────────────────────────────────────
_last_run_time = None


def daily_job_runner():
    global _last_run_time
    _last_run_time = datetime.now(timezone.utc).isoformat()
    print(f"\nDaily runner started at {_last_run_time}")

    db       = SessionLocal()
    profiles = db.query(Profile).all()
    print(f"   Processing {len(profiles)} profile(s)...")

    for p in profiles:
        try:
            skills      = p.skills or []
            github_data = p.github_langs or {}
            github_langs = github_data if isinstance(github_data, list) else github_data.get("top_languages", [])
            sent_keys    = p.sent_job_keys or []

            # Fetch from all 4 sources
            raw  = remotive_jobs(skills) + arbeitnow_jobs() + jobicy_jobs() + jsearch_jobs(skills)
            fresh = filter_seen_jobs(deduplicate_jobs(raw), sent_keys)
            jobs  = rank_jobs(fresh, skills, github_langs)[:5]

            if not jobs:
                print(f"   No fresh jobs for {p.email} — skipping email")
                continue

            send_email(p.email, jobs, skills, github_langs)

            # Record sent keys
            new_keys = [[j.get("title", "").lower(), j.get("company", "").lower()] for j in jobs]
            p.sent_job_keys = (sent_keys or []) + new_keys
            p.last_sent     = _last_run_time
            db.commit()

        except Exception as e:
            print(f"   Error for {p.email}: {e}")
            db.rollback()

    db.close()
    print("Daily runner complete\n")


# ─── Scheduler ────────────────────────────────────────────────────────────────
scheduler = BackgroundScheduler(timezone="Asia/Kolkata")
scheduler.add_job(daily_job_runner, "cron", hour=7, minute=0)
scheduler.start()


# ─── API Endpoints ────────────────────────────────────────────────────────────

@app.get("/")
def home():
    return {"status": "career agent running", "version": "2.0"}


@app.get("/status")
def status():
    db    = SessionLocal()
    total = db.query(Profile).count()
    db.close()

    jobs_list = scheduler.get_jobs()
    next_run  = jobs_list[0].next_run_time.isoformat() if jobs_list else "unknown"

    return {
        "total_users":       total,
        "scheduler_running": scheduler.running,
        "next_run_time":     next_run,
        "last_run_time":     _last_run_time or "never",
        "timestamp":         datetime.now(timezone.utc).isoformat(),
    }


@app.post("/trigger")
def trigger_now():
    """Manually fire the daily job runner once (useful for testing)."""
    db    = SessionLocal()
    total = db.query(Profile).count()
    db.close()
    try:
        daily_job_runner()
    except Exception as e:
        return {"status": "error", "detail": str(e)}
    return {"status": "triggered", "profiles_processed": total}


@app.delete("/unsubscribe/{email}")
def unsubscribe(email: str):
    db      = SessionLocal()
    profile = db.query(Profile).filter(Profile.email == email).first()
    if not profile:
        db.close()
        return {"status": "not_found"}
    db.delete(profile)
    db.commit()
    db.close()
    return {"status": "unsubscribed"}


@app.post("/profile")
async def save_profile(
    file:     UploadFile = File(...),
    github:   str        = Form(...),
    linkedin: str        = Form(""),
    email:    str        = Form(...),
):
    # Parse PDF
    text   = " ".join(p.extract_text() for p in PyPDF2.PdfReader(file.file).pages)
    skills = extract_skills(text)

    # GitHub analysis
    github_data  = analyze_github(github)
    github_langs = github_data.get("top_languages", [])

    # Add GitHub language labels to skill set if missing
    for lang in github_langs:
        if lang not in ALL_SKILLS:
            ALL_SKILLS.append(lang)

    # Fetch initial job matches
    raw  = remotive_jobs(skills) + arbeitnow_jobs() + jobicy_jobs() + jsearch_jobs(skills)
    jobs = rank_jobs(deduplicate_jobs(raw), skills, github_langs)[:5]

    # Persist profile
    db = SessionLocal()
    existing = db.query(Profile).filter(Profile.email == email).first()
    if existing:
        existing.github      = github
        existing.linkedin    = linkedin
        existing.skills      = skills
        existing.github_langs = github_data
    else:
        db.add(Profile(
            email=email, github=github, linkedin=linkedin,
            skills=skills, github_langs=github_data,
            sent_job_keys=[], created_at=datetime.now(timezone.utc).isoformat(),
        ))
    db.commit()
    db.close()

    return {
        "message":      "profile stored",
        "skills":       skills,
        "github_langs": github_langs,
        "jobs":         jobs,
    }
