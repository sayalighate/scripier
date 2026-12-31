"""All tunable rules live here: tracks, levels, skills, locations.

Edit this file to change what gets matched. Patterns are Python regexes,
matched case-insensitively unless noted.
"""
from __future__ import annotations

# ---------------------------------------------------------------- tracks
# A job's track is decided from its TITLE first, in this priority order.
# Generic "Software Engineer" titles land in `software_engineer`, then may be
# upgraded to another track when the description is dominated by that stack.
TRACKS: dict[str, dict] = {
    "genai_agentic": {
        "label": "GenAI / Agentic AI / ML",
        "title": [
            r"\bgen(?:erative)?[\s-]?ai\b", r"\bllms?\b", r"\bagentic\b", r"\bai[\s-]?agents?\b",
            r"\bagents?\s+engineer", r"\bai\s*/\s*ml\b", r"\bml\s*/\s*ai\b",
            r"\b(?:applied\s+)?ai\s+(?:engineer|developer|scientist|research)",
            r"\bai\s+(?:software|backend|platform|solutions?|application)\s+(?:engineer|developer)",
            r"\b(?:ml|machine[\s-]learning)\s+(?:engineer|developer|scientist)",
            r"\bmlops\b", r"\bnlp\b", r"\bprompt\s+engineer", r"\bconversational\s+ai\b",
            r"\bdata\s+scientist\b", r"\bresearch\s+engineer\b", r"\bai\s+intern",
            r"\bai\b.*\b(?:engineer|developer|intern|trainee)\b",
        ],
        # description keywords used to upgrade generic SWE roles
        "desc": [
            r"\bllms?\b", r"\bgenerative\s+ai\b", r"\bgen\s?ai\b", r"\blangchain\b", r"\blanggraph\b",
            r"\bllamaindex\b", r"\brag\b", r"\bagentic\b", r"\bai\s+agents?\b", r"\bvector\s+(?:db|database|store)",
            r"\bprompt\s+engineering\b", r"\bfine[\s-]?tun", r"\bopenai\b", r"\bhugging\s?face\b",
        ],
    },
    "java": {
        "label": "Java Backend",
        "title": [r"\bjava\b(?!\s*script)", r"\bspring\b", r"\bj2ee\b", r"\bjvm\b", r"\bkotlin\b"],
        "desc": [r"\bjava\b(?!\s*script)", r"\bspring\s?boot\b", r"\bspring\b", r"\bhibernate\b", r"\bj2ee\b", r"\bjpa\b"],
    },
    "python_backend": {
        "label": "Python / Backend",
        "title": [
            r"\bpython\b", r"\bback[\s-]?end\b", r"\bdjango\b", r"\bfast\s?api\b", r"\bflask\b",
            r"\bserver[\s-]side\b", r"\bapi\s+(?:engineer|developer)\b", r"\bplatform\s+engineer\b",
            r"\bgolang\b", r"\bnode(?:\.?js)?\s+(?:engineer|developer)\b",
        ],
        "desc": [r"\bpython\b", r"\bdjango\b", r"\bfast\s?api\b", r"\bflask\b", r"\bcelery\b", r"\bpydantic\b"],
    },
    "software_engineer": {
        "label": "Software Engineer (general)",
        "title": [
            r"\bsoftware\s+(?:development\s+)?(?:engineer|developer|engineering)\b", r"\bsde\b", r"\bswe\b",
            r"\bmember\s+of\s+technical\s+staff\b", r"\bmts\b", r"\bfull[\s-]?stack\b",
            r"\bapplication\s+(?:developer|engineer)\b", r"\bprogrammer\b",
            r"\b(?:graduate|associate|junior|trainee)\s+engineer\b", r"\bengineer(?:ing)?\s+(?:trainee|intern)\b",
            r"\bsoftware\s+intern", r"\bdeveloper\b", r"\btechnology\s+(?:analyst|associate)\b",
            r"\bproduct\s+engineer\b", r"\bfounding\s+engineer\b", r"^engineer\b",
        ],
        "desc": [],
    },
}
TRACK_ORDER = ["genai_agentic", "java", "python_backend", "software_engineer"]
# A generic SWE job is moved to another track when that track's description
# keywords hit at least this many distinct times.
UPGRADE_MIN_HITS = 3

# Titles we never want (seniority above ~3 YOE, or off-stack roles).
EXCLUDE_TITLE = [
    r"\bsenior\b", r"\bsr\.?\b", r"\bstaff\b", r"\bprincipal\b", r"\blead\b", r"\bleader\b",
    r"\bmanager\b", r"\bmanagement\b", r"\bdirector\b", r"\bhead\b", r"\bvp\b", r"\bvice\s+president\b",
    r"\barchitect\b", r"\bdistinguished\b", r"\bfellow\b", r"\bchief\b", r"\bexpert\b",
    r"\b(?:iii|iv|v)\b", r"\b(?:sde|swe|engineer|developer|mts)[\s-]*(?:3|4|5)\b", r"\bl[5-9]\b",
    r"\bfront[\s-]?end\b", r"\bui\b", r"\bux\b", r"\bios\b", r"\bandroid\b", r"\bmobile\b", r"\bflutter\b",
    r"\breact\s+native\b", r"\bqa\b", r"\bquality\b", r"\btest(?:ing|er)?\b", r"\bsdet\b", r"\bautomation\s+test",
    r"\bsales\b", r"\bmarketing\b", r"\brecruit", r"\btalent\b", r"\baccount\s+(?:executive|manager)",
    r"\bsupport\b", r"\bcustomer\b", r"\bdesigner\b", r"\bhr\b", r"\bfinance\b", r"\blegal\b",
    r"\bsap\b", r"\bsalesforce\s+developer\b", r"\bservicenow\b", r"\bmainframe\b", r"\bembedded\b",
    r"\bfirmware\b", r"\bhardware\b", r"\bvlsi\b", r"\basic\b", r"\bfpga\b", r"\brtl\b", r"\bsilicon\b",
    r"\bgame\b", r"\bunity\b", r"\bunreal\b", r"\b\.net\b", r"\bc#\b", r"\bphp\b", r"\bwordpress\b",
    r"\bsolutions?\s+engineer\b", r"\bsales\s+engineer\b", r"\bpre[\s-]?sales\b", r"\bfield\s+engineer\b",
    r"\bnetwork\s+engineer\b", r"\bsite\s+reliability\b", r"\bsre\b", r"\bdevops\b",
    r"\bsecurity\b", r"\bdata\s+(?:analyst|entry)\b", r"\bbusiness\s+analyst\b", r"\bproduct\s+manager\b",
    r"\bprogram\s+manager\b", r"\bproject\s+manager\b", r"\bscrum\b", r"\bconsultant\b",
]

# ---------------------------------------------------------------- levels
LEVELS = {
    "experienced": "Experienced (~2 YOE)",
    "fresher": "Fresher / Entry level",
    "intern": "Internship / Apprenticeship",
    "unclear": "Experience not stated",
}
INTERN_TITLE = [
    r"\bintern(?:ship)?s?\b", r"\bapprentice(?:ship)?s?\b", r"\bco[\s-]?op\b",
    r"\bsummer\s+(?:analyst|associate|engineer)", r"\bindustrial\s+training\b", r"\bstudent\b",
]
FRESHER_TITLE = [
    r"\bfreshers?\b", r"\btrainee\b", r"\bgraduate\b", r"\bnew\s+grad", r"\bentry[\s-]?level\b", r"\bcampus\b",
    r"\bjunior\b", r"\bjr\.?\b", r"\buniversity\b", r"\bearly\s+career\b", r"\b(?:20(?:24|25|26|27))\s+(?:batch|grad)",
    r"\b(?:sde|swe|engineer|developer|mts)[\s-]*(?:i|1)\b(?!\s*i)", r"\blevel\s*(?:i|1)\b", r"\bl[1-2]\b",
    r"\bassociate\s+(?:software|engineer|developer|ml|ai|data)", r"\bgraduate\s+engineer",
]
EXPERIENCED_TITLE = [
    r"\b(?:sde|swe|engineer|developer|mts)[\s-]*(?:ii|2)\b", r"\blevel\s*(?:ii|2)\b", r"\bl3\b",
    r"\bmid[\s-]?level\b",
]
# Minimum-years range accepted for the "experienced" list (you have ~2 YOE).
EXP_MIN_YEARS = 1
EXP_MAX_YEARS = 3

# ---------------------------------------------------------------- location
INDIA_TERMS = [
    r"\bindia\b", r"\bbharat\b", r"\bbengaluru\b", r"\bbangalore\b", r"\bhyderabad\b", r"\bsecunderabad\b",
    r"\bpune\b", r"\bmumbai\b", r"\bnavi\s+mumbai\b", r"\bthane\b", r"\bgurgaon\b", r"\bgurugram\b",
    r"\bnoida\b", r"\bgreater\s+noida\b", r"\bdelhi\b", r"\bncr\b", r"\bchennai\b", r"\bkolkata\b",
    r"\bahmedabad\b", r"\bgandhinagar\b", r"\bkochi\b", r"\bcochin\b", r"\btrivandrum\b",
    r"\bthiruvananthapuram\b", r"\bjaipur\b", r"\bindore\b", r"\bchandigarh\b", r"\bmohali\b",
    r"\bcoimbatore\b", r"\bmysore\b", r"\bmysuru\b", r"\bnagpur\b", r"\bbhubaneswar\b", r"\bvadodara\b",
    r"\bsurat\b", r"\bgoa\b", r"\blucknow\b", r"\bvisakhapatnam\b", r"\bvizag\b", r"\bmangalore\b",
    r"\bmangaluru\b", r"\bbhopal\b", r"\bdehradun\b", r"\bkarnataka\b", r"\btelangana\b", r"\bmaharashtra\b",
    r"\btamil\s+nadu\b", r"\bharyana\b", r"\bkerala\b", r"\bgujarat\b", r"\bwest\s+bengal\b", r"\bind\b",
]
REMOTE_TERMS = [r"\bremote\b", r"\bwork\s+from\s+home\b", r"\bwfh\b", r"\banywhere\b", r"\bdistributed\b", r"\bvirtual\b"]
# Remote roles open to India even without naming it.
REMOTE_REGION_OK = [r"\bapac\b", r"\basia\b", r"\bworldwide\b", r"\bglobal\b", r"\banywhere\b", r"\bemea\s*/\s*apac\b"]

# ---------------------------------------------------------------- skills
# name -> regex. Shown in the `skills` CSV column when found in title/description.
# Patterns wrapped in "(?-i:...)" are case-sensitive.
SKILLS: dict[str, str] = {
    # GenAI / agentic
    "LLM": r"\bllms?\b|large\s+language\s+models?",
    "GenAI": r"\bgen(?:erative)?[\s-]?ai\b",
    "Agentic AI": r"\bagentic\b|\bai\s+agents?\b|multi[\s-]agent",
    "RAG": r"(?-i:\bRAG\b)|retrieval[\s-]augmented",
    "LangChain": r"\blangchain\b",
    "LangGraph": r"\blanggraph\b",
    "LlamaIndex": r"\bllama[\s-]?index\b",
    "CrewAI": r"\bcrew\s?ai\b",
    "AutoGen": r"\bautogen\b",
    "MCP": r"(?-i:\bMCP\b)|model\s+context\s+protocol",
    "OpenAI API": r"\bopenai\b|\bgpt-?[345o]",
    "Prompt Engineering": r"prompt\s+engineering",
    "Fine-tuning": r"fine[\s-]?tun(?:e|ing)|\blora\b|\bpeft\b|\brlhf\b",
    "Vector DB": r"vector\s+(?:db|database|store|search)|\bpinecone\b|\bweaviate\b|\bqdrant\b|\bmilvus\b|\bchroma(?:db)?\b|\bfaiss\b|\bpgvector\b",
    "Hugging Face": r"hugging\s?face|\btransformers\b",
    "PyTorch": r"\bpytorch\b",
    "TensorFlow": r"\btensorflow\b|\bkeras\b",
    "NLP": r"(?-i:\bNLP\b)|natural\s+language\s+processing",
    "Machine Learning": r"machine\s+learning|(?-i:\bML\b)",
    "MLOps": r"\bmlops\b|\bmlflow\b|\bkubeflow\b",
    # Languages
    "Python": r"\bpython\b",
    "Java": r"\bjava\b(?!\s*script)",
    "Kotlin": r"\bkotlin\b",
    "Go": r"\bgolang\b|(?-i:\bGo\b)(?=\s*(?:,|/|\)|and|or|lang))",
    "Node.js": r"\bnode(?:\.?js)?\b",
    "TypeScript": r"\btypescript\b",
    "C++": r"c\+\+",
    "Scala": r"\bscala\b",
    "Rust": r"(?-i:\bRust\b)",
    "SQL": r"\bsql\b",
    # Frameworks
    "Spring Boot": r"spring\s?boot",
    "Spring": r"\bspring\b(?!\s?boot)",
    "Hibernate/JPA": r"\bhibernate\b|(?-i:\bJPA\b)",
    "Django": r"\bdjango\b",
    "FastAPI": r"\bfast\s?api\b",
    "Flask": r"\bflask\b",
    "React": r"\breact(?:\.?js)?\b",
    # Data / infra
    "PostgreSQL": r"\bpostgres(?:ql)?\b",
    "MySQL": r"\bmysql\b",
    "MongoDB": r"\bmongo(?:db)?\b",
    "Redis": r"\bredis\b",
    "Elasticsearch": r"\belastic\s?search\b|\bopensearch\b",
    "Kafka": r"\bkafka\b",
    "RabbitMQ": r"\brabbitmq\b",
    "Spark": r"(?-i:\bSpark\b)|pyspark",
    "Airflow": r"\bairflow\b",
    "Docker": r"\bdocker\b",
    "Kubernetes": r"\bkubernetes\b|\bk8s\b",
    "AWS": r"(?-i:\bAWS\b)|amazon\s+web\s+services",
    "GCP": r"(?-i:\bGCP\b)|google\s+cloud",
    "Azure": r"\bazure\b",
    "Microservices": r"micro[\s-]?services?",
    "REST APIs": r"\brest(?:ful)?\b(?:\s+apis?)?",
    "GraphQL": r"\bgraphql\b",
    "gRPC": r"\bgrpc\b",
    "System Design": r"system\s+design|distributed\s+systems?",
    "DSA": r"data\s+structures|algorithms|(?-i:\bDSA\b)",
    "CI/CD": r"ci\s*/\s*cd|github\s+actions|jenkins",
    "Linux": r"\blinux\b",
    "Git": r"(?-i:\bgit\b|\bGit\b)",
}

# ---------------------------------------------------------------- runtime
# Long runs are fine, so per-company caps are generous.
WORKERS = 24             # parallel companies
SAVE_EVERY = 20          # rewrite output CSVs after every N companies finish
DETAIL_FETCH_LIMIT = 400 # max per-company detail calls (Workday/SmartRecruiters/Eightfold)
# Some ATS APIs rate-limit hard; cap how many companies on them are fetched at once.
ATS_CONCURRENCY = {"workable": 2, "workday": 6, "eightfold": 4, "smartrecruiters": 6}
_SEARCHES = ["software engineer", "software developer", "python", "java", "backend", "machine learning",
             "AI engineer", "generative AI", "LLM", "data scientist", "intern", "graduate", "fresher",
             "trainee", "apprentice", "associate engineer", "developer", "full stack"]
WORKDAY_QUERIES = _SEARCHES
EIGHTFOLD_QUERIES = _SEARCHES
AMAZON_QUERIES = ["software development engineer", "python", "java", "machine learning", "generative ai",
                  "intern", "backend", "university", "applied scientist", "data engineer"]
