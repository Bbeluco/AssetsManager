"""Carteira local: API HTTP no loopback e SQLite criptografado com SQLCipher."""

from __future__ import annotations

import os
import csv
import io
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, has_request_context, jsonify, make_response, request, send_from_directory
from sqlcipher3 import dbapi2 as sqlite


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("PORTFOLIO_DB", ROOT / "data" / "carteira.db"))
DIST = ROOT / "dist"
app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
app.json.sort_keys = False

CATEGORIES = [
    ("acoes_internacionais", "Ações Internacionais", "25"),
    ("acoes_nacionais", "Ações Nacionais", "20"),
    ("fundos_imobiliarios", "Fundos Imobiliários", "0"),
    ("reits", "REITs", "15"),
    ("criptomoedas", "Criptomoedas", "5"),
    ("renda_fixa", "Renda Fixa", "35"),
    ("renda_fixa_internacional", "Renda Fixa Internacional", "0"),
]
CATEGORY_IDS = {row[0] for row in CATEGORIES}
USD_CLASSES = {"acoes_internacionais", "reits", "renda_fixa_internacional"}
FIXED_CLASSES = {"renda_fixa", "renda_fixa_internacional"}
DIVIDEND_BASELINE = "2026-01-01"
ISSUER_DIVIDENDS = {
    # Parcelas publicadas pelo RI da Fleury e ausentes da resposta do Dados B3 em 16/12/2026.
    # (tipo, data-com, pagamento, valor bruto por ação, aprovação, fonte)
    "FLRY3": [
        ("DIVIDENDO", "2025-12-02", "2026-05-05", "0.40365826606", "2025-11-27",
         "https://ri.fleury.com.br/jcp-e-dividendos/"),
        ("DIVIDENDO", "2025-12-02", "2026-09-02", "0.13027153132", "2025-11-27",
         "https://ri.fleury.com.br/jcp-e-dividendos/"),
    ],
}
QUESTION_GROUPS = {
    "acoes_nacionais": "cerrado",
    "acoes_internacionais": "cerrado",
    "fundos_imobiliarios": "imobiliario",
}
QUESTIONS = [
    ("cerrado", "ROE", "ROE historicamente maior que 5%? (Considere anos anteriores)."),
    ("cerrado", "CAGR", "Tem um crescimento de receitas (Ou lucro) superior a 5% nos últimos 5 anos?"),
    ("cerrado", "DIVIDENDOS", "A empresa tem um histórico de pagamento de dividendos?"),
    ("cerrado", "TECNOLOGIA E PESQUISA", "A empresa investe amplamente em pesquisa e inovação? Setor Obsoleto = SEMPRE NÃO"),
    ("cerrado", "TEMPO DE MERCADO", "Tem mais de 30 anos de mercado? (Fundação)"),
    ("cerrado", "VANTAGENS COMPETITIVAS", "É líder nacional ou mundial no setor em que atua? (Só considera se for LÍDER, primeira colocada)"),
    ("cerrado", "PERENIDADE", "O setor em que a empresa atua tem mais de 100 anos?"),
    ("cerrado", "TAMANHO", "A empresa é uma BLUE CHIP?"),
    ("cerrado", "GOVERNANÇA", "A empresa tem uma boa gestão? Histórico de corrupção = SEMPRE NÃO"),
    ("cerrado", "INDEPENDÊNCIA", "É livre de controle ESTATAL ou concentração em cliente único?"),
    ("cerrado", "POUCO ENDIVIDADA", "Div. Líquida/EBITDA é menor que 2 nos últimos 5 anos?"),
    ("cerrado", "CONTABILIDADE", "A empresa apresenta bons controles de custo e boa analise de gastos?"),
    ("cerrado", "RE-INVESTIMENTO", "A empresa NAO necessita constantemente de emissao de titulos para se captalizar?"),
    ("imobiliario", "Localização", "Os imóveis desse Fundo Imobiliário estão localizados em regiões nobres?"),
    ("imobiliario", "Propriedades", "As propriedades são novas e não consomem manutenção excessiva?"),
    ("imobiliario", "P/VP", "O fundo imobiliário está negociado abaixo do P/VP 1? (Acima de 1,5, eu descarto o investimento em qualquer hipótese)"),
    ("imobiliario", "Dividendos", "Distribui dividendos a mais de 4 anos consistentemente?"),
    ("imobiliario", "Dependência", "Não é dependende de um único inquilino ou imóvel?"),
    ("imobiliario", "Setor", "O Yield está dentro ou acima da média para fundos imobiliários do mesmo tipo?"),
]

connection = None
session_tokens = set()
demo_sessions = {}
db_lock = threading.RLock()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def decimal(value, *, allow_zero=True):
    try:
        normalized = str(value).replace("R$", "").replace("\u00a0", "").replace(" ", "").strip()
        if "," in normalized:
            normalized = normalized.replace(".", "").replace(",", ".")
        result = Decimal(normalized)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Número inválido")
    if not result.is_finite() or result < 0 or (not allow_zero and result == 0):
        raise ValueError("O valor deve ser positivo")
    return result


def amount(value):
    return str(value.quantize(Decimal("0.01")))


def db():
    if has_request_context():
        demo_token = request.cookies.get("portfolio_demo")
        if demo_token:
            demo = demo_sessions.get(demo_token)
            if demo is None:
                raise ValueError("Demonstração encerrada")
            return demo
    if connection is None:
        raise ValueError("Carteira bloqueada")
    return connection


def is_demo_request():
    return has_request_context() and request.cookies.get("portfolio_demo") in demo_sessions


def open_encrypted(password):
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = DB_PATH.exists()
    conn = sqlite.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite.Row
    try:
        version = conn.execute("PRAGMA cipher_version").fetchone()
        if not version or not version[0]:
            raise RuntimeError("SQLCipher não está disponível")
        # PRAGMA key não aceita parâmetros vinculados; duplicar aspas evita SQL injetado.
        conn.execute("PRAGMA key = '" + password.replace("'", "''") + "'")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        conn.execute("PRAGMA cipher_memory_security = ON")
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("PRAGMA foreign_keys = ON")
        if not existing:
            os.chmod(DB_PATH, 0o600)
            initialize(conn)
        ensure_dividend_schema(conn)
        return conn
    except Exception:
        conn.close()
        if not existing and DB_PATH.exists():
            DB_PATH.unlink()
        raise


def initialize(conn):
    conn.executescript("""
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE targets (
            category TEXT PRIMARY KEY,
            percentage TEXT NOT NULL
        );
        CREATE TABLE questions (
            id INTEGER PRIMARY KEY,
            group_name TEXT NOT NULL,
            criterion TEXT NOT NULL,
            prompt TEXT NOT NULL,
            position INTEGER NOT NULL
        );
        CREATE TABLE assets (
            id INTEGER PRIMARY KEY,
            category TEXT NOT NULL,
            ticker TEXT NOT NULL,
            quantity TEXT NOT NULL,
            manual_value TEXT,
            manual_price TEXT,
            manual_score INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(category, ticker)
        );
        CREATE TABLE answers (
            asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
            answer INTEGER NOT NULL CHECK(answer IN (0, 1)),
            PRIMARY KEY(asset_id, question_id)
        );
        CREATE TABLE quotes (
            asset_id INTEGER PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
            price TEXT NOT NULL,
            currency TEXT NOT NULL,
            source TEXT NOT NULL,
            quoted_at TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY,
            asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('compra','venda')),
            quantity TEXT NOT NULL,
            price TEXT NOT NULL,
            currency TEXT NOT NULL,
            exchange_rate TEXT,
            traded_at TEXT NOT NULL
        );
    """)
    conn.executemany("INSERT INTO targets VALUES (?, ?)", [(key, pct) for key, _, pct in CATEGORIES])
    conn.executemany(
        "INSERT INTO questions (group_name, criterion, prompt, position) VALUES (?, ?, ?, ?)",
        [(group, criterion, prompt, index) for index, (group, criterion, prompt) in enumerate(QUESTIONS)],
    )
    conn.commit()


def brazil_today():
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()


def ensure_dividend_schema(conn):
    """Adiciona proventos ao banco SQLCipher existente, sem recriar posições."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS dividend_positions (
            asset_id INTEGER PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
            as_of TEXT NOT NULL,
            quantity TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dividend_position_changes (
            id INTEGER PRIMARY KEY,
            asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            effective_at TEXT NOT NULL,
            delta TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dividend_events (
            id INTEGER PRIMARY KEY,
            asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            source TEXT NOT NULL CHECK(source IN ('brapi', 'manual', 'dados_b3', 'emissor')),
            label TEXT NOT NULL,
            record_date TEXT,
            payment_date TEXT,
            rate TEXT NOT NULL,
            approved_on TEXT,
            fetched_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS dividend_events_asset ON dividend_events(asset_id);
        CREATE INDEX IF NOT EXISTS dividend_changes_asset_date ON dividend_position_changes(asset_id, effective_at);
    """)
    schema = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='dividend_events'").fetchone()[0]
    if "'emissor'" not in schema:
        conn.execute("SAVEPOINT dividend_source_migration")
        try:
            conn.execute("""
                CREATE TABLE dividend_events_new (
                    id INTEGER PRIMARY KEY,
                    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
                    source TEXT NOT NULL CHECK(source IN ('brapi', 'manual', 'dados_b3', 'emissor')),
                    label TEXT NOT NULL,
                    record_date TEXT,
                    payment_date TEXT,
                    rate TEXT NOT NULL,
                    approved_on TEXT,
                    fetched_at TEXT NOT NULL
                )
            """)
            conn.execute("INSERT INTO dividend_events_new SELECT * FROM dividend_events")
            conn.execute("DROP TABLE dividend_events")
            conn.execute("ALTER TABLE dividend_events_new RENAME TO dividend_events")
            conn.execute("CREATE INDEX dividend_events_asset ON dividend_events(asset_id)")
            conn.execute("RELEASE SAVEPOINT dividend_source_migration")
        except Exception:
            conn.execute("ROLLBACK TO SAVEPOINT dividend_source_migration")
            conn.execute("RELEASE SAVEPOINT dividend_source_migration")
            raise
    conn.execute("""
        INSERT INTO dividend_positions(asset_id, as_of, quantity)
        SELECT a.id, ?, a.quantity FROM assets a
        WHERE a.category='acoes_nacionais'
          AND NOT EXISTS (SELECT 1 FROM dividend_positions p WHERE p.asset_id=a.id)
    """, (DIVIDEND_BASELINE,))
    conn.commit()


def start_dividend_position(asset_id, quantity, as_of=None):
    db().execute("INSERT INTO dividend_positions(asset_id,as_of,quantity) VALUES (?,?,?)",
                 (asset_id, as_of or brazil_today(), str(quantity)))


def change_dividend_position(asset_id, delta, effective_at=None):
    if delta:
        db().execute("INSERT INTO dividend_position_changes(asset_id,effective_at,delta) VALUES (?,?,?)",
                     (asset_id, effective_at or now(), str(delta)))


def seed_demo(conn):
    """Cria uma carteira fictícia apenas na conexão em memória da demonstração."""
    targets = {
        "acoes_internacionais": "25", "acoes_nacionais": "30", "fundos_imobiliarios": "10",
        "reits": "10", "criptomoedas": "5", "renda_fixa": "15",
        "renda_fixa_internacional": "5",
    }
    conn.executemany("UPDATE targets SET percentage=? WHERE category=?",
                     [(value, category) for category, value in targets.items()])
    conn.execute("INSERT INTO settings(key,value) VALUES ('usd_brl','5.10')")
    conn.execute("INSERT INTO settings(key,value) VALUES ('usd_brl_at',?)", (now() + " (exemplo)",))
    examples = [
        ("acoes_internacionais", "MUNDO", "6", None, "400", 9),
        ("acoes_internacionais", "GLOBAL", "3", None, "250", 7),
        ("acoes_nacionais", "SOLR3", "70", None, "27.50", 9),
        ("acoes_nacionais", "LUMA3", "55", None, "34.20", 7),
        ("acoes_nacionais", "NORTE3", "100", None, "12.80", 5),
        ("fundos_imobiliarios", "PRED11", "25", None, "97", 5),
        ("reits", "TORRE", "4", None, "65", 4),
        ("criptomoedas", "MOEDA", "0.012", None, "120000", 3),
        ("renda_fixa", "Título fictício IPCA+ 2032", "1", "12000", None, 10),
        ("renda_fixa_internacional", "Bond fictício 2030", "1", "3500", None, 10),
    ]
    year = int(brazil_today()[:4])
    asset_ids = {}
    for category, ticker, quantity, value, price, score in examples:
        cursor = conn.execute("""
            INSERT INTO assets(category,ticker,quantity,manual_value,manual_price,manual_score,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?)
        """, (category, ticker, quantity, value, price, score, now(), now()))
        asset_ids[ticker] = cursor.lastrowid
        if category == "acoes_nacionais":
            initial_quantity = "80" if ticker == "NORTE3" else quantity
            conn.execute("INSERT INTO dividend_positions(asset_id,as_of,quantity) VALUES (?,?,?)",
                         (cursor.lastrowid, f"{year}-01-01", initial_quantity))
    question_ids = [row[0] for row in conn.execute(
        "SELECT id FROM questions WHERE group_name='cerrado' ORDER BY position"
    )]
    conn.executemany("INSERT INTO answers(asset_id,question_id,answer) VALUES (?,?,?)",
                     [(asset_ids["SOLR3"], question_id, int(index < 11))
                      for index, question_id in enumerate(question_ids)])
    trade_at = f"{year}-09-01T12:00:00+00:00"
    conn.execute("""
        INSERT INTO transactions(asset_id,kind,quantity,price,currency,exchange_rate,traded_at)
        VALUES (?,'compra','20','12.80','BRL',NULL,?)
    """, (asset_ids["NORTE3"], trade_at))
    conn.execute("INSERT INTO dividend_position_changes(asset_id,effective_at,delta) VALUES (?,?,?)",
                 (asset_ids["NORTE3"], trade_at, "20"))
    dividends = [
        ("SOLR3", "DIVIDENDO", f"{year}-03-15", f"{year}-04-15", "0.45"),
        ("SOLR3", "DIVIDENDO", f"{year}-05-01", f"{year}-06-15", "0.20"),
        ("NORTE3", "JCP", f"{year}-05-15", f"{year}-06-15", "0.12"),
        ("NORTE3", "DIVIDENDO", f"{year}-11-15", f"{year}-12-27", "0.15"),
        ("LUMA3", "DIVIDENDO", f"{year}-12-20", f"{year + 1}-01-15", "0.30"),
    ]
    conn.executemany("""
        INSERT INTO dividend_events(asset_id,source,label,record_date,payment_date,rate,approved_on,fetched_at)
        VALUES (?,'manual',?,?,?,?,NULL,?)
    """, [(asset_ids[ticker], label, record_date, payment_date, rate, now())
          for ticker, label, record_date, payment_date, rate in dividends])
    conn.commit()


def get_setting(key):
    row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(key, value):
    db().execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def get_questions():
    return [dict(row) for row in db().execute("SELECT * FROM questions ORDER BY position")]


def asset_rows():
    rows = db().execute("""
        SELECT a.*, q.price AS quote_price, q.currency AS quote_currency,
               q.source AS quote_source, q.quoted_at, q.fetched_at
        FROM assets a LEFT JOIN quotes q ON q.asset_id = a.id
        ORDER BY a.category, a.ticker
    """).fetchall()
    question_rows = get_questions()
    by_group = {}
    for q in question_rows:
        by_group.setdefault(q["group_name"], []).append(q)
    answers = {}
    for row in db().execute("SELECT asset_id, question_id, answer FROM answers"):
        answers.setdefault(row["asset_id"], {})[row["question_id"]] = bool(row["answer"])
    fx = Decimal(get_setting("usd_brl") or "0")
    output = []
    for row in rows:
        asset = dict(row)
        group = QUESTION_GROUPS.get(asset["category"])
        qlist = by_group.get(group, [])
        asset_answers = answers.get(asset["id"], {})
        complete = bool(qlist) and len(asset_answers) == len(qlist)
        if complete:
            score = sum(1 if v else -1 for v in asset_answers.values())
            score_source = "perguntas"
        elif asset["manual_score"] is not None:
            score = asset["manual_score"]
            score_source = "informada"
        else:
            score = 0
            score_source = "pendente"
        quantity = Decimal(asset["quantity"])
        price = asset["quote_price"] or asset["manual_price"]
        currency = asset["quote_currency"] or ("USD" if asset["category"] in USD_CLASSES else "BRL")
        price_brl = None
        if price is not None:
            factor = fx if currency == "USD" else Decimal("1")
            if factor > 0:
                price_brl = Decimal(price) * factor
        if asset["category"] in FIXED_CLASSES and asset["manual_value"] is not None:
            value_brl = Decimal(asset["manual_value"])
            value_source = "saldo informado"
        elif price_brl is not None:
            value_brl = quantity * price_brl
            value_source = asset["quote_source"] or "preço informado"
        elif asset["manual_value"] is not None:
            value_brl = Decimal(asset["manual_value"])
            value_source = "valor informado"
            if quantity > 0:
                price_brl = value_brl / quantity
        else:
            value_brl = None
            value_source = "sem cotação"
        asset.update({
            "answers": {str(k): v for k, v in asset_answers.items()},
            "question_group": group,
            "answers_complete": complete,
            "score": score,
            "score_source": score_source,
            "price_brl": str(price_brl.quantize(Decimal("0.00000001"))) if price_brl is not None else None,
            "value_brl": amount(value_brl) if value_brl is not None else None,
            "value_source": value_source,
        })
        output.append(asset)
    return output


def state():
    assets = asset_rows()
    category_totals = {key: Decimal("0") for key, _, _ in CATEGORIES}
    missing = []
    for asset in assets:
        if asset["value_brl"] is None:
            missing.append(asset["ticker"])
        else:
            category_totals[asset["category"]] += Decimal(asset["value_brl"])
    total = sum(category_totals.values(), Decimal("0"))
    targets = {row["category"]: row["percentage"] for row in db().execute("SELECT * FROM targets")}
    return {
        "assets": assets,
        "questions": get_questions(),
        "categories": [
            {"id": key, "name": name, "target": targets[key],
             "value": amount(category_totals[key]),
             "actual": str((category_totals[key] / total * 100).quantize(Decimal("0.01"))) if total else "0"}
            for key, name, _ in CATEGORIES
        ],
        "total": amount(total),
        "missing_values": missing,
        "usd_brl": get_setting("usd_brl"),
        "usd_brl_at": get_setting("usd_brl_at"),
        "transactions": [dict(row) for row in db().execute(
            "SELECT t.*, a.ticker FROM transactions t JOIN assets a ON a.id=t.asset_id ORDER BY t.traded_at DESC, t.id DESC LIMIT 100"
        )],
    }


def require_auth():
    demo_token = request.cookies.get("portfolio_demo")
    if demo_token:
        if demo_token in demo_sessions:
            return None
        return jsonify(error="Demonstração encerrada"), 401
    if connection is None or request.cookies.get("portfolio_session") not in session_tokens:
        return jsonify(error="Carteira bloqueada"), 401
    return None


@app.before_request
def guard():
    if request.host not in {"127.0.0.1", "localhost", "127.0.0.1:8765", "localhost:8765", "127.0.0.1:5173", "localhost:5173"}:
        return jsonify(error="Host não autorizado"), 403
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("Origin")
        if origin and origin not in {
            "http://127.0.0.1:8765", "http://localhost:8765",
            "http://127.0.0.1:5173", "http://localhost:5173",
        }:
            return jsonify(error="Origem não autorizada"), 403
    if request.path.startswith("/api/") and request.path not in {"/api/status", "/api/setup", "/api/unlock", "/api/demo/start"}:
        return require_auth()


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:"
    return response


@app.errorhandler(ValueError)
def bad_input(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(sqlite.IntegrityError)
def duplicate(error):
    return jsonify(error="Ativo duplicado ou dados inválidos"), 409


@app.route("/api/status")
def status():
    return jsonify(exists=DB_PATH.exists(), unlocked=require_auth() is None, demo=is_demo_request())


@app.route("/api/setup", methods=["POST"])
def setup():
    global connection
    if request.cookies.get("portfolio_demo"):
        raise ValueError("Encerre a demonstração antes de criar a carteira")
    if DB_PATH.exists():
        return jsonify(error="A carteira já existe"), 409
    password = (request.json or {}).get("password", "")
    if len(password) < 12:
        raise ValueError("Escolha uma senha com pelo menos 12 caracteres")
    with db_lock:
        connection = open_encrypted(password)
        token = secrets.token_urlsafe(32)
        session_tokens.add(token)
    response = make_response(jsonify(ok=True))
    response.set_cookie("portfolio_session", token, httponly=True, samesite="Strict", path="/")
    return response


@app.route("/api/unlock", methods=["POST"])
def unlock():
    global connection
    if request.cookies.get("portfolio_demo"):
        raise ValueError("Encerre a demonstração antes de desbloquear a carteira")
    if not DB_PATH.exists():
        return jsonify(error="Crie a carteira primeiro"), 404
    password = (request.json or {}).get("password", "")
    with db_lock:
        try:
            candidate = open_encrypted(password)
        except sqlite.DatabaseError:
            return jsonify(error="Senha incorreta ou banco danificado"), 401
        if connection is not None:
            connection.close()
        connection = candidate
        token = secrets.token_urlsafe(32)
        session_tokens.add(token)
    response = make_response(jsonify(ok=True))
    response.set_cookie("portfolio_session", token, httponly=True, samesite="Strict", path="/")
    return response


@app.route("/api/lock", methods=["POST"])
def lock():
    global connection
    with db_lock:
        demo_token = request.cookies.get("portfolio_demo")
        demo = demo_sessions.pop(demo_token, None)
        if demo is not None:
            demo.close()
        if connection is not None:
            connection.close()
        connection = None
        session_tokens.clear()
    response = make_response(jsonify(ok=True))
    response.delete_cookie("portfolio_session", path="/")
    response.delete_cookie("portfolio_demo", path="/")
    return response


@app.route("/api/demo/start", methods=["POST"])
def start_demo():
    global connection
    with db_lock:
        previous = demo_sessions.pop(request.cookies.get("portfolio_demo"), None)
        if previous is not None:
            previous.close()
        if connection is not None:
            connection.close()
        connection = None
        session_tokens.clear()
        candidate = sqlite.connect(":memory:", check_same_thread=False)
        candidate.row_factory = sqlite.Row
        try:
            candidate.execute("PRAGMA foreign_keys = ON")
            candidate.execute("PRAGMA temp_store = MEMORY")
            initialize(candidate)
            ensure_dividend_schema(candidate)
            seed_demo(candidate)
        except Exception:
            candidate.close()
            raise
        token = secrets.token_urlsafe(32)
        demo_sessions[token] = candidate
    response = make_response(jsonify(ok=True, demo=True))
    response.delete_cookie("portfolio_session", path="/")
    response.set_cookie("portfolio_demo", token, httponly=True, samesite="Strict", path="/")
    return response


@app.route("/api/demo/end", methods=["POST"])
def end_demo():
    with db_lock:
        demo = demo_sessions.pop(request.cookies.get("portfolio_demo"), None)
        if demo is not None:
            demo.close()
    response = make_response(jsonify(ok=True))
    response.delete_cookie("portfolio_demo", path="/")
    return response


@app.route("/api/state")
def get_state():
    with db_lock:
        return jsonify(state())


@app.route("/api/settings", methods=["PUT"])
def save_settings():
    payload = request.json or {}
    targets = payload.get("targets")
    if targets is not None:
        if set(targets) != CATEGORY_IDS:
            raise ValueError("Informe todas as classes")
        numbers = {key: decimal(value) for key, value in targets.items()}
        if any(value > 100 for value in numbers.values()) or sum(numbers.values()) != 100:
            raise ValueError("A soma dos percentuais deve ser 100%")
        with db_lock:
            db().executemany("UPDATE targets SET percentage=? WHERE category=?", [(str(value), key) for key, value in numbers.items()])
            db().commit()
    if "usd_brl" in payload:
        fx = decimal(payload["usd_brl"], allow_zero=False)
        with db_lock:
            set_setting("usd_brl", fx)
            set_setting("usd_brl_at", now() + " (manual)")
            db().commit()
    return jsonify(state())


def validate_asset(payload, existing=None):
    category = payload.get("category", existing["category"] if existing else None)
    ticker = str(payload.get("ticker", existing["ticker"] if existing else "")).strip().upper()
    if category not in CATEGORY_IDS or not ticker or len(ticker) > 80:
        raise ValueError("Classe ou código inválido")
    quantity = decimal(payload.get("quantity", existing["quantity"] if existing else "0"))
    manual_value = payload.get("manual_value", existing["manual_value"] if existing else None)
    manual_price = payload.get("manual_price", existing["manual_price"] if existing else None)
    score = payload.get("manual_score", existing["manual_score"] if existing else None)
    if manual_value in ("", None):
        manual_value = None
    else:
        manual_value = str(decimal(manual_value))
    if manual_price in ("", None):
        manual_price = None
    else:
        manual_price = str(decimal(manual_price, allow_zero=False))
    if score in ("", None):
        score = None
    else:
        try:
            score = int(score)
        except (ValueError, TypeError):
            raise ValueError("Nota inválida")
        if score < -13 or score > 13:
            raise ValueError("A nota deve estar entre -13 e 13")
    return category, ticker, str(quantity), manual_value, manual_price, score


def save_answers(asset_id, payload, category):
    if "answers" not in payload:
        return
    group = QUESTION_GROUPS.get(category)
    allowed = {row["id"] for row in db().execute("SELECT id FROM questions WHERE group_name=?", (group,))} if group else set()
    answers = payload["answers"] or {}
    if any(int(key) not in allowed for key in answers):
        raise ValueError("Pergunta inválida para esta classe")
    db().execute("DELETE FROM answers WHERE asset_id=?", (asset_id,))
    db().executemany(
        "INSERT INTO answers VALUES (?, ?, ?)",
        [(asset_id, int(key), int(bool(value))) for key, value in answers.items() if value is not None],
    )


@app.route("/api/assets", methods=["POST"])
def add_asset():
    payload = request.json or {}
    category, ticker, quantity, value, price, score = validate_asset(payload)
    with db_lock:
        cursor = db().execute(
            "INSERT INTO assets (category,ticker,quantity,manual_value,manual_price,manual_score,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (category, ticker, quantity, value, price, score, now(), now()),
        )
        if category == "acoes_nacionais":
            start_dividend_position(cursor.lastrowid, quantity)
        save_answers(cursor.lastrowid, payload, category)
        db().commit()
        return jsonify(state())


@app.route("/api/assets/<int:asset_id>", methods=["PUT", "DELETE"])
def change_asset(asset_id):
    with db_lock:
        existing = db().execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not existing:
            return jsonify(error="Ativo não encontrado"), 404
        if request.method == "DELETE":
            db().execute("DELETE FROM assets WHERE id=?", (asset_id,))
        else:
            payload = request.json or {}
            category, ticker, quantity, value, price, score = validate_asset(payload, existing)
            changed_at = now()
            db().execute(
                "UPDATE assets SET category=?,ticker=?,quantity=?,manual_value=?,manual_price=?,manual_score=?,updated_at=? WHERE id=?",
                (category, ticker, quantity, value, price, score, changed_at, asset_id),
            )
            if category != existing["category"] or ticker != existing["ticker"]:
                db().execute("DELETE FROM dividend_events WHERE asset_id=?", (asset_id,))
                db().execute("DELETE FROM dividend_position_changes WHERE asset_id=?", (asset_id,))
                db().execute("DELETE FROM dividend_positions WHERE asset_id=?", (asset_id,))
                if category == "acoes_nacionais":
                    start_dividend_position(asset_id, quantity)
            elif category == "acoes_nacionais":
                change_dividend_position(asset_id, Decimal(quantity) - Decimal(existing["quantity"]), changed_at)
            if category != existing["category"]:
                db().execute("DELETE FROM answers WHERE asset_id=?", (asset_id,))
            save_answers(asset_id, payload, category)
        db().commit()
        return jsonify(state())


@app.route("/api/questions/<int:question_id>", methods=["PUT"])
def change_question(question_id):
    payload = request.json or {}
    criterion = str(payload.get("criterion", "")).strip()
    prompt = str(payload.get("prompt", "")).strip()
    if not criterion or not prompt or len(criterion) > 100 or len(prompt) > 500:
        raise ValueError("Preencha critério e pergunta")
    with db_lock:
        cursor = db().execute("UPDATE questions SET criterion=?,prompt=? WHERE id=?", (criterion, prompt, question_id))
        if not cursor.rowcount:
            return jsonify(error="Pergunta não encontrada"), 404
        db().commit()
        return jsonify(state())


@app.route("/api/questions", methods=["POST"])
def add_question():
    payload = request.json or {}
    group = payload.get("group_name")
    criterion = str(payload.get("criterion", "")).strip()
    prompt = str(payload.get("prompt", "")).strip()
    if group not in {"cerrado", "imobiliario"} or not criterion or not prompt:
        raise ValueError("Preencha tipo, critério e pergunta")
    if len(criterion) > 100 or len(prompt) > 500:
        raise ValueError("Pergunta muito longa")
    with db_lock:
        position = db().execute("SELECT COALESCE(MAX(position), 0) + 1 FROM questions").fetchone()[0]
        db().execute("INSERT INTO questions (group_name, criterion, prompt, position) VALUES (?,?,?,?)", (group, criterion, prompt, position))
        db().commit()
        return jsonify(state())


@app.route("/api/import", methods=["POST"])
def import_snapshot():
    """Importa CSV ou tabela Markdown sem criar arquivo de texto no disco."""
    text = str((request.json or {}).get("text", ""))
    if not text or len(text) > 100_000:
        raise ValueError("Cole uma tabela pequena")
    aliases = {name.casefold(): key for key, name, _ in CATEGORIES}
    aliases.update({key: key for key, _, _ in CATEGORIES})
    parsed = []
    if any(line.lstrip().startswith("|") for line in text.splitlines()):
        rows = []
        for line in text.splitlines():
            if not line.lstrip().startswith("|"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if aliases.get(cells[0].casefold()):
                if len(cells) < 6:
                    raise ValueError("Tabela Markdown sem colunas de valor, nota e quantidade")
                rows.append([cells[0], cells[1], cells[5], cells[2], cells[4]])
    else:
        rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    for index, row in enumerate(rows, start=1):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) != 5:
            raise ValueError(f"Linha {index}: use classe;código;quantidade;valor em BRL;nota")
        if index == 1 and row[0].strip().casefold() in {"classe", "tipo"}:
            continue
        category = aliases.get(row[0].strip().casefold())
        if not category:
            raise ValueError(f"Linha {index}: classe desconhecida")
        parsed.append(validate_asset({
            "category": category, "ticker": row[1], "quantity": row[2],
            "manual_value": row[3], "manual_score": row[4],
        }))
    if not parsed:
        raise ValueError("Nenhum ativo encontrado")
    with db_lock:
        try:
            for category, ticker, quantity, value, price, score in parsed:
                cursor = db().execute(
                    "INSERT INTO assets (category,ticker,quantity,manual_value,manual_price,manual_score,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (category, ticker, quantity, value, price, score, now(), now()),
                )
                if category == "acoes_nacionais":
                    start_dividend_position(cursor.lastrowid, quantity)
            db().commit()
        except Exception:
            db().rollback()
            raise
        return jsonify(state())


@app.route("/api/transactions", methods=["POST"])
def add_transaction():
    payload = request.json or {}
    asset_id = int(payload.get("asset_id", 0))
    kind = payload.get("kind")
    if kind not in {"compra", "venda"}:
        raise ValueError("Operação inválida")
    quantity = decimal(payload.get("quantity"), allow_zero=False)
    price_in_brl = payload.get("price_brl") not in (None, "")
    if price_in_brl and kind != "compra":
        raise ValueError("Preço em BRL está disponível apenas para aportes")
    price = decimal(payload.get("price_brl") if price_in_brl else payload.get("price"), allow_zero=False)
    exchange_rate = payload.get("exchange_rate")
    if exchange_rate not in (None, ""):
        exchange_rate = str(decimal(exchange_rate, allow_zero=False))
    else:
        exchange_rate = None
    with db_lock:
        row = db().execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            return jsonify(error="Ativo não encontrado"), 404
        current = Decimal(row["quantity"])
        updated = current + quantity if kind == "compra" else current - quantity
        if updated < 0:
            raise ValueError("Venda maior que a posição atual")
        currency = "BRL" if price_in_brl else "USD" if row["category"] in USD_CLASSES else "BRL"
        manual_value = row["manual_value"]
        if manual_value is not None:
            if currency == "BRL":
                factor = Decimal("1")
            elif exchange_rate:
                factor = Decimal(exchange_rate)
            elif get_setting("usd_brl"):
                factor = Decimal(get_setting("usd_brl"))
            elif current > 0:
                factor = (Decimal(manual_value) / current) / price
            else:
                raise ValueError("Informe o câmbio USD/BRL antes de registrar a operação")
            delta = quantity * price * factor
            new_value = Decimal(manual_value) + delta if kind == "compra" else Decimal(manual_value) - delta
            manual_value = str(max(Decimal("0"), new_value))
        elif row["category"] in FIXED_CLASSES and kind == "compra":
            factor = Decimal(exchange_rate or get_setting("usd_brl") or "1") if currency == "USD" else Decimal("1")
            manual_value = str(quantity * price * factor)
        traded_at = payload.get("traded_at") or now()
        db().execute("UPDATE assets SET quantity=?,manual_value=?,updated_at=? WHERE id=?", (str(updated), manual_value, now(), asset_id))
        db().execute(
            "INSERT INTO transactions (asset_id,kind,quantity,price,currency,exchange_rate,traded_at) VALUES (?,?,?,?,?,?,?)",
            (asset_id, kind, str(quantity), str(price), currency, exchange_rate, traded_at),
        )
        if row["category"] == "acoes_nacionais":
            change_dividend_position(asset_id, quantity if kind == "compra" else -quantity, traded_at)
        db().commit()
        result = state()
        if price_in_brl:
            result["registered_value_brl"] = amount(quantity * price)
        return jsonify(result)


def fetch_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "CarteiraLocal/0.1", **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as response:
        import json
        return json.load(response)


def dividend_date(value, field="Data", required=False):
    if value in (None, ""):
        if required:
            raise ValueError(f"{field} é obrigatória")
        return None
    candidate = str(value)[:10]
    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        raise ValueError(f"{field} inválida")


def dividend_rate(value):
    return format(decimal(value, allow_zero=False).normalize(), "f")


def dividend_quantity(asset_id, record_date):
    baseline = db().execute("SELECT as_of,quantity FROM dividend_positions WHERE asset_id=?", (asset_id,)).fetchone()
    if not baseline or not record_date or record_date < baseline["as_of"]:
        return None
    quantity = Decimal(baseline["quantity"])
    for row in db().execute("""
        SELECT delta FROM dividend_position_changes
        WHERE asset_id=? AND substr(effective_at,1,10)>=? AND substr(effective_at,1,10)<=?
    """, (asset_id, baseline["as_of"], record_date)):
        quantity += Decimal(row["delta"])
    return max(Decimal("0"), quantity)


def dividend_state(year):
    year = int(year)
    if year < 2026 or year > 2100:
        raise ValueError("Escolha um ano entre 2026 e 2100")
    assets = [dict(row) for row in db().execute(
        "SELECT id,ticker,quantity FROM assets WHERE category='acoes_nacionais' ORDER BY ticker"
    )]
    today = brazil_today()
    events = []
    by_asset = {asset["id"]: {"ticker": asset["ticker"], "gross": Decimal("0"),
                              "past": Decimal("0"), "future": Decimal("0"),
                              "undated": Decimal("0"), "by_type": {}, "events": 0,
                              "uncalculated_events": 0}
                for asset in assets}
    monthly = [{"month": month, "gross": Decimal("0"), "by_asset": {}}
               for month in range(1, 13)]
    past = Decimal("0")
    future = Decimal("0")
    undated = Decimal("0")
    uncalculated_events = 0
    for row in db().execute("""
        SELECT e.*, a.ticker FROM dividend_events e JOIN assets a ON a.id=e.asset_id
        WHERE a.category='acoes_nacionais'
          AND (substr(e.payment_date,1,4)=? OR (e.payment_date IS NULL AND substr(e.record_date,1,4)=?))
        ORDER BY COALESCE(e.payment_date,e.record_date) DESC, a.ticker, e.id
    """, (str(year), str(year))):
        event = dict(row)
        event["source_url"] = next((item[5] for item in ISSUER_DIVIDENDS.get(event["ticker"], [])
                                    if event["source"] == "emissor" and
                                    (event["label"], event["record_date"], event["payment_date"], event["rate"])
                                    == item[:4]), None)
        quantity = dividend_quantity(event["asset_id"], event["record_date"])
        gross = Decimal(amount(quantity * Decimal(event["rate"]))) if quantity is not None else None
        event["eligible_quantity"] = str(quantity) if quantity is not None else None
        event["estimated_gross"] = amount(gross) if gross is not None else None
        event["status"] = ("sem_data_com" if not event["record_date"] else
                           "sem_posicao_historica" if quantity is None else
                           "pagamento_a_definir" if not event["payment_date"] else
                           "data_passada" if event["payment_date"] <= today else "programado")
        events.append(event)
        asset_totals = by_asset[event["asset_id"]]
        asset_totals["events"] += 1
        if gross is None:
            asset_totals["uncalculated_events"] += 1
            uncalculated_events += 1
        if gross is not None:
            asset_totals["gross"] += gross
            asset_totals["by_type"][event["label"]] = asset_totals["by_type"].get(event["label"], Decimal("0")) + gross
            if event["payment_date"]:
                month = monthly[int(event["payment_date"][5:7]) - 1]
                month["gross"] += gross
                month_asset = month["by_asset"].setdefault(event["asset_id"], {
                    "gross": Decimal("0"), "future": Decimal("0"),
                })
                month_asset["gross"] += gross
                if event["payment_date"] <= today:
                    past += gross
                    asset_totals["past"] += gross
                else:
                    future += gross
                    asset_totals["future"] += gross
                    month_asset["future"] += gross
            else:
                undated += gross
                asset_totals["undated"] += gross
    gross_total = sum((item["gross"] for item in by_asset.values()), Decimal("0"))
    return {
        "year": year,
        "today": today,
        "events": events,
        "by_asset": [{"asset_id": asset_id, "ticker": item["ticker"],
                      "estimated_gross": amount(item["gross"]), "events": item["events"],
                      "past_payment_dates": amount(item["past"]),
                      "future_payments": amount(item["future"]),
                      "without_payment_date": amount(item["undated"]),
                      "uncalculated_events": item["uncalculated_events"],
                      "by_type": {label: amount(value) for label, value in item["by_type"].items()}}
                     for asset_id, item in by_asset.items()],
        "monthly": [{"month": item["month"], "estimated_gross": amount(item["gross"]),
                     "by_asset": [{"asset_id": asset_id,
                                   "ticker": by_asset[asset_id]["ticker"],
                                   "estimated_gross": amount(values["gross"]),
                                   "future_gross": amount(values["future"])}
                                  for asset_id, values in item["by_asset"].items()]}
                    for item in monthly],
        "summary": {"estimated_gross": amount(gross_total), "past_payment_dates": amount(past),
                    "future_payments": amount(future), "without_payment_date": amount(undated),
                    "uncalculated_events": uncalculated_events},
        "last_refreshed": get_setting("dividends_refreshed_at"),
    }


@app.route("/api/dividends")
def get_dividends():
    year = request.args.get("year", brazil_today()[:4])
    with db_lock:
        return jsonify(dividend_state(year))


@app.route("/api/dividends/refresh", methods=["POST"])
def refresh_dividends():
    if is_demo_request():
        with db_lock:
            return jsonify(state=dividend_state(request.args.get("year", brazil_today()[:4])), updated=[], missing=[])
    with db_lock:
        assets = {row["ticker"]: row["id"] for row in db().execute(
            "SELECT id,ticker FROM assets WHERE category='acoes_nacionais' ORDER BY ticker"
        )}
    if not assets:
        raise ValueError("Adicione ações brasileiras antes de consultar proventos")
    parsed = {}
    errors = []
    share_types = {"3": "ON", "4": "PN", "5": "PNA", "6": "PNB", "11": "UNT"}
    for ticker in assets:
        share_type = share_types.get("11" if ticker.endswith("11") else ticker[-1])
        if not share_type:
            errors.append(f"{ticker}: classe de ação não identificada")
            continue
        url = "https://dadosb3.com/empresas/" + urllib.parse.quote(ticker, safe="") + "/dividendos"
        try:
            payload = fetch_json(url)
        except urllib.error.HTTPError as error:
            detail = "limite gratuito atingido" if error.code == 429 else f"HTTP {error.code}"
            errors.append(f"{ticker}: {detail}")
            continue
        except (urllib.error.URLError, TimeoutError, ValueError):
            errors.append(f"{ticker}: consulta indisponível")
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("proventos"), list):
            errors.append(f"{ticker}: resposta inválida")
            continue
        records = []
        seen = set()
        for event in payload["proventos"]:
            if (not isinstance(event, dict) or event.get("tipo_acao") != share_type
                    or event.get("tipo") not in {"DIVIDENDO", "JCP", "RENDIMENTO"}
                    or event.get("valor") in (None, "")):
                continue
            try:
                rate = dividend_rate(event["valor"])
                record_date = dividend_date(event.get("data_com"))
                payment_date = dividend_date(event.get("data_pagamento"))
                approved_on = dividend_date(event.get("data_aprovacao"))
            except ValueError:
                continue
            if payment_date and payment_date < DIVIDEND_BASELINE:
                continue
            if not payment_date and record_date and record_date < DIVIDEND_BASELINE:
                continue
            item = (event["tipo"], record_date, payment_date, rate, approved_on)
            if item not in seen:
                seen.add(item)
                records.append(("dados_b3", *item, now()))
        for label, record_date, payment_date, rate, approved_on, _ in ISSUER_DIVIDENDS.get(ticker, []):
            if not any(existing_label == label and existing_record == record_date and
                       existing_payment == payment_date and
                       abs(Decimal(existing_rate) - Decimal(rate)) < Decimal("0.000001")
                       for _, existing_label, existing_record, existing_payment, existing_rate, _, _ in records):
                records.append(("emissor", label, record_date, payment_date, rate, approved_on, now()))
        parsed[ticker] = records
    if not parsed:
        raise ValueError("Não foi possível consultar os proventos no Dados B3: " + "; ".join(errors))
    with db_lock:
        try:
            for ticker, records in parsed.items():
                asset_id = assets[ticker]
                db().execute("DELETE FROM dividend_events WHERE asset_id=? AND source IN ('brapi','dados_b3','emissor')", (asset_id,))
                for source, label, record_date, payment_date, rate, approved_on, fetched_at in records:
                    existing = db().execute("""
                        SELECT 1 FROM dividend_events WHERE asset_id=? AND source='manual'
                          AND label=? AND record_date IS ? AND payment_date IS ? AND rate=?
                    """, (asset_id, label, record_date, payment_date, rate)).fetchone()
                    if not existing:
                        db().execute("""
                            INSERT INTO dividend_events(asset_id,source,label,record_date,payment_date,rate,approved_on,fetched_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """, (asset_id, source, label, record_date, payment_date, rate, approved_on, fetched_at))
            set_setting("dividends_refreshed_at", now())
            db().commit()
        except Exception:
            db().rollback()
            raise
        return jsonify({"state": dividend_state(request.args.get("year", brazil_today()[:4])),
                        "updated": list(parsed), "missing": sorted(set(assets) - set(parsed)),
                        "errors": errors})


@app.route("/api/dividends/manual", methods=["POST"])
def add_manual_dividend():
    payload = request.json or {}
    try:
        asset_id = int(payload.get("asset_id", 0))
    except (ValueError, TypeError):
        raise ValueError("Escolha uma ação brasileira")
    label = str(payload.get("label", "")).upper()
    if label not in {"DIVIDENDO", "JCP"}:
        raise ValueError("Escolha dividendo ou JCP")
    record_date = dividend_date(payload.get("record_date"), "Data-com", required=True)
    payment_date = dividend_date(payload.get("payment_date"), "Data de pagamento")
    if payment_date and payment_date < record_date:
        raise ValueError("O pagamento não pode ser anterior à data-com")
    rate = dividend_rate(payload.get("rate"))
    with db_lock:
        asset = db().execute("SELECT id FROM assets WHERE id=? AND category='acoes_nacionais'", (asset_id,)).fetchone()
        if not asset:
            raise ValueError("Escolha uma ação brasileira")
        existing = db().execute("""
            SELECT 1 FROM dividend_events WHERE asset_id=? AND label=? AND record_date=?
              AND payment_date IS ? AND rate=?
        """, (asset_id, label, record_date, payment_date, rate)).fetchone()
        if existing:
            raise ValueError("Esse provento já está cadastrado")
        db().execute("""
            INSERT INTO dividend_events(asset_id,source,label,record_date,payment_date,rate,approved_on,fetched_at)
            VALUES (?, 'manual', ?, ?, ?, ?, NULL, ?)
        """, (asset_id, label, record_date, payment_date, rate, now()))
        db().commit()
        return jsonify(dividend_state(request.args.get("year", brazil_today()[:4])))


@app.route("/api/dividends/manual/<int:event_id>", methods=["DELETE"])
def delete_manual_dividend(event_id):
    with db_lock:
        deleted = db().execute("DELETE FROM dividend_events WHERE id=? AND source='manual'", (event_id,))
        if not deleted.rowcount:
            return jsonify(error="Provento manual não encontrado"), 404
        db().commit()
        return jsonify(dividend_state(request.args.get("year", brazil_today()[:4])))


def fetch_fx():
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    start = (today - timedelta(days=10)).strftime("%m-%d-%Y")
    end = today.strftime("%m-%d-%Y")
    url = "https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/" \
        "CotacaoDolarPeriodo(dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)?" + urllib.parse.urlencode({
            "@dataInicial": f"'{start}'", "@dataFinalCotacao": f"'{end}'",
            "$top": "1", "$orderby": "dataHoraCotacao desc", "$format": "json",
            "$select": "cotacaoVenda,dataHoraCotacao",
        }, quote_via=urllib.parse.quote)
    rows = fetch_json(url).get("value", [])
    if not rows or not rows[0].get("cotacaoVenda"):
        raise ValueError("PTAX USD/BRL indisponível no Banco Central")
    return decimal(rows[0]["cotacaoVenda"], allow_zero=False), rows[0]["dataHoraCotacao"]


def fetch_asset_quote(asset):
    category = asset["category"]
    ticker = asset["ticker"]
    if category in FIXED_CLASSES:
        return None
    if category in {"acoes_nacionais", "fundos_imobiliarios"}:
        if category == "fundos_imobiliarios":
            raise ValueError("Cotação automática de FII ainda indisponível; mantenha o valor informado")
        data = fetch_json(f"https://dadosb3.com/empresas/{urllib.parse.quote(ticker, safe='')}/multiplos")
        share_class = data.get("classe_consultada") or {}
        if share_class and share_class.get("ticker", "").upper() != ticker.upper():
            raise ValueError("Dados B3 retornou outra classe de ação")
        class_price = share_class.get("hoje") or {}
        valuation = data.get("valuation") or {}
        price = class_price.get("preco_da_classe") if share_class else valuation.get("preco")
        quoted_at = class_price.get("data_preco") if share_class else valuation.get("data_preco")
        if not price or not quoted_at:
            raise ValueError("Cotação da classe indisponível no Dados B3")
        if date.fromisoformat(quoted_at) < date.today() - timedelta(days=10):
            raise ValueError("Cotação do Dados B3 está antiga")
        return str(decimal(price, allow_zero=False)), "BRL", "Dados B3 (fechamento)", quoted_at
    if category == "criptomoedas":
        coin_id = {"BTC": "bitcoin", "ADA": "cardano"}.get(ticker.upper())
        if not coin_id:
            raise ValueError("Criptomoeda sem identificador CoinGecko cadastrado")
        url = "https://api.coingecko.com/api/v3/simple/price?" + urllib.parse.urlencode({
            "ids": coin_id, "vs_currencies": "brl", "include_last_updated_at": "true",
        })
        data = fetch_json(url).get(coin_id) or {}
        if not data.get("brl") or not data.get("last_updated_at"):
            raise ValueError("Cotação indisponível no CoinGecko")
        quoted_at = datetime.fromtimestamp(data["last_updated_at"], timezone.utc).isoformat(timespec="seconds")
        return str(decimal(data["brl"], allow_zero=False)), "BRL", "CoinGecko", quoted_at
    if category in USD_CLASSES:
        url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(ticker, safe="") + "?range=5d&interval=1d"
        chart = fetch_json(url).get("chart") or {}
        results = chart.get("result") or []
        if not results:
            raise ValueError("Cotação indisponível no Yahoo Finance")
        meta = results[0].get("meta") or {}
        if meta.get("symbol", "").upper() != ticker.upper() or meta.get("currency") != "USD":
            raise ValueError("Ticker ou moeda divergente no Yahoo Finance")
        if not meta.get("regularMarketPrice") or not meta.get("regularMarketTime"):
            raise ValueError("Cotação indisponível no Yahoo Finance")
        quoted_at = datetime.fromtimestamp(meta["regularMarketTime"], timezone.utc).isoformat(timespec="seconds")
        return str(decimal(meta["regularMarketPrice"], allow_zero=False)), "USD", "Yahoo Finance", quoted_at
    raise ValueError("Classe sem fonte de cotação automática")


@app.route("/api/quotes/refresh", methods=["POST"])
def refresh_quotes():
    if is_demo_request():
        with db_lock:
            return jsonify(state=state(), updated=[], errors=[])
    payload = request.json or {}
    selected_id = payload.get("asset_id")
    errors = []
    updated = []
    with db_lock:
        if selected_id is None:
            try:
                fx, quoted_at = fetch_fx()
                set_setting("usd_brl", fx)
                set_setting("usd_brl_at", quoted_at + " (Banco Central/PTAX)")
                db().commit()
            except (ValueError, urllib.error.URLError, TimeoutError) as error:
                errors.append("USD/BRL: " + str(error))
        rows = db().execute("SELECT id, category, ticker FROM assets ORDER BY id").fetchall()
        for row in rows:
            if selected_id is not None and row["id"] != int(selected_id):
                continue
            if row["category"] in FIXED_CLASSES:
                continue
            try:
                quote = fetch_asset_quote(row)
                if quote:
                    price, currency, source, quoted_at = quote
                    db().execute(
                        "INSERT INTO quotes (asset_id,price,currency,source,quoted_at,fetched_at) VALUES (?,?,?,?,?,?) "
                        "ON CONFLICT(asset_id) DO UPDATE SET price=excluded.price,currency=excluded.currency,source=excluded.source,quoted_at=excluded.quoted_at,fetched_at=excluded.fetched_at",
                        (row["id"], price, currency, source, quoted_at, now()),
                    )
                    db().commit()
                    updated.append(row["ticker"])
            except (ValueError, urllib.error.URLError, TimeoutError) as error:
                errors.append(row["ticker"] + ": " + str(error))
        return jsonify(state=state(), updated=updated, errors=errors)


def simulate(data, contribution):
    assets = data["assets"]
    if not assets:
        raise ValueError("Adicione ativos antes de simular")
    if data["missing_values"]:
        raise ValueError("Informe valor ou preço para: " + ", ".join(data["missing_values"]))
    total = Decimal(data["total"])
    after = total + contribution
    gaps = {}
    eligible_by_category = {}
    warnings = []
    for category in data["categories"]:
        key = category["id"]
        eligible = [a for a in assets if a["category"] == key and a["score"] > 0 and
                    (a["price_brl"] is not None and Decimal(a["price_brl"]) > 0 or key in FIXED_CLASSES)]
        eligible_by_category[key] = eligible
        target_value = after * Decimal(category["target"]) / 100
        gap = max(Decimal("0"), target_value - Decimal(category["value"]))
        gaps[key] = gap if eligible else Decimal("0")
        if gap > 0 and not eligible:
            warnings.append(category["name"] + " não tem ativo elegível com nota e preço positivos")
    gap_sum = sum(gaps.values(), Decimal("0"))
    budgets = {key: (min(contribution, gap_sum) * gap / gap_sum if gap_sum else Decimal("0")) for key, gap in gaps.items()}
    def allocate(category, budget):
        key = category["id"]
        candidates = eligible_by_category[key]
        if not budget or not candidates:
            return []
        score_sum = sum(Decimal(a["score"]) for a in candidates)
        # As notas definem a proporção do valor final dentro da classe.
        # O aporte disponível pode cobrir apenas parte do déficit da classe.
        category_target = Decimal(category["value"]) + budget
        desired = {}
        for asset in candidates:
            target = category_target * Decimal(asset["score"]) / score_sum
            desired[asset["id"]] = max(Decimal("0"), target - Decimal(asset["value_brl"]))
        desired_sum = sum(desired.values())
        if not desired_sum:
            return []
        planned = {a["id"]: desired[a["id"]] * min(Decimal("1"), budget / desired_sum) for a in candidates}
        allocations = {}
        if key in FIXED_CLASSES:
            for asset in candidates:
                allocations[asset["id"]] = planned[asset["id"]].quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        else:
            steps = {
                "acoes_nacionais": Decimal("1"),
                "fundos_imobiliarios": Decimal("1"),
                "acoes_internacionais": Decimal("0.0001"),
                "reits": Decimal("0.0001"),
                "criptomoedas": Decimal("0.000001"),
            }
            step = steps[key]
            for asset in candidates:
                price = Decimal(asset["price_brl"])
                units = (planned[asset["id"]] / price / step).to_integral_value(rounding=ROUND_DOWN)
                allocations[asset["id"]] = units * step * price
        results = []
        for asset in candidates:
            value = allocations.get(asset["id"], Decimal("0"))
            if value < Decimal("0.01"):
                continue
            results.append({
                "asset_id": asset["id"], "ticker": asset["ticker"], "category": key, "score": asset["score"],
                "value": amount(value), "quantity": None if key in FIXED_CLASSES else
                    str((value / Decimal(asset["price_brl"])).quantize(
                        Decimal("0.000001") if key == "criptomoedas" else
                        Decimal("0.0001") if key in {"acoes_internacionais", "reits"} else Decimal("1"),
                        rounding=ROUND_DOWN,
                    )),
                "price_brl": asset["price_brl"],
            })
        return results

    suggestions_by_category = {category["id"]: allocate(category, budgets[category["id"]])
                               for category in data["categories"]}
    spent_first_pass = sum((Decimal(item["value"]) for items in suggestions_by_category.values()
                            for item in items), Decimal("0"))
    # A sobra das compras inteiras também participa da distribuição entre
    # classes. Não altera as quantidades inteiras já sugeridas nesta rodada.
    remainder = contribution - spent_first_pass
    if remainder > 0 and gap_sum:
        for category in data["categories"]:
            key = category["id"]
            if key in {"acoes_nacionais", "fundos_imobiliarios"} or not gaps[key]:
                continue
            extra = remainder * gaps[key] / gap_sum
            suggestions_by_category[key] = allocate(category, budgets[key] + extra)
    suggestions = [item for items in suggestions_by_category.values() for item in items]
    spent_total = sum((Decimal(item["value"]) for item in suggestions), Decimal("0"))
    spent_by_category = {key: sum((Decimal(item["value"]) for item in suggestions_by_category[key]),
                                  Decimal("0")) for key in budgets}
    return {
        "contribution": amount(contribution),
        "after": amount(after),
        "spent": amount(spent_total),
        "remainder": amount(contribution - spent_total),
        "budgets": {key: amount(value) for key, value in spent_by_category.items()},
        "suggestions": sorted(suggestions, key=lambda item: (-Decimal(item["value"]), item["ticker"])),
        "warnings": warnings,
        "method": "Déficit por classe; dentro de cada classe, valor final proporcional à nota individual. Compare com a AUVP.",
    }


@app.route("/api/simulate", methods=["POST"])
def run_simulation():
    contribution = decimal((request.json or {}).get("contribution"), allow_zero=False)
    with db_lock:
        return jsonify(simulate(state(), contribution))


@app.route("/")
@app.route("/<path:path>")
def frontend(path=""):
    if not DIST.exists():
        return "Execute npm run build antes de iniciar o servidor.", 503
    requested = DIST / path
    if path and requested.is_file() and requested.resolve().is_relative_to(DIST.resolve()):
        return send_from_directory(DIST, path)
    return send_from_directory(DIST, "index.html")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False, threaded=False, load_dotenv=False)
