import tempfile
import unittest
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path

from backend import app as portfolio


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        portfolio.DB_PATH = Path(self.temp.name) / "carteira.db"
        portfolio.connection = None
        portfolio.session_tokens.clear()
        self.client = portfolio.app.test_client()
        response = self.client.post("/api/setup", json={"password": "uma senha longa de teste"})
        self.assertEqual(response.status_code, 200, response.json)

    def tearDown(self):
        for demo in portfolio.demo_sessions.values():
            demo.close()
        portfolio.demo_sessions.clear()
        if portfolio.connection:
            portfolio.connection.close()
        portfolio.connection = None
        portfolio.session_tokens.clear()
        self.temp.cleanup()

    def test_quotes_refresh_uses_keyless_sources_and_share_class_price(self):
        for category, ticker, quantity in (
            ("acoes_nacionais", "ITUB3", "10"),
            ("acoes_internacionais", "IVV", "2"),
            ("criptomoedas", "BTC", "0.01"),
            ("renda_fixa", "Tesouro IPCA+", "1"),
        ):
            response = self.client.post("/api/assets", json={
                "category": category, "ticker": ticker, "quantity": quantity, "manual_value": "100",
            })
            self.assertEqual(response.status_code, 200, response.json)

        def source(url, headers=None):
            if "CotacaoDolarPeriodo" in url:
                self.assertIn("dataHoraCotacao%20desc", url)
                return {"value": [{"cotacaoVenda": 5.8, "dataHoraCotacao": "2026-12-15 13:07:31"}]}
            if "/ITUB3/multiplos" in url:
                return {"valuation": {"preco": 37.61, "data_preco": portfolio.date.today().isoformat()},
                        "classe_consultada": {"ticker": "ITUB3", "hoje": {
                            "preco_da_classe": 41.51, "data_preco": portfolio.date.today().isoformat()}}}
            if "/chart/IVV" in url:
                return {"chart": {"result": [{"meta": {
                    "symbol": "IVV", "currency": "USD", "regularMarketPrice": 688.94,
                    "regularMarketTime": 1797368400}}]}}
            if "coingecko.com" in url:
                return {"bitcoin": {"brl": 252909, "last_updated_at": 1797427827}}
            raise AssertionError(url)

        with patch.object(portfolio, "fetch_json", side_effect=source) as fetch:
            response = self.client.post("/api/quotes/refresh", json={})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(set(response.json["updated"]), {"ITUB3", "IVV", "BTC"})
        self.assertEqual(response.json["errors"], [])
        assets = {item["ticker"]: item for item in response.json["state"]["assets"]}
        self.assertEqual(assets["ITUB3"]["quote_price"], "41.51")
        self.assertEqual(assets["ITUB3"]["value_brl"], "415.10")
        self.assertEqual(assets["IVV"]["quote_currency"], "USD")
        self.assertEqual(assets["IVV"]["value_brl"], "7991.70")
        self.assertEqual(assets["BTC"]["quote_source"], "CoinGecko")
        self.assertEqual(assets["TESOURO IPCA+"]["value_source"], "saldo informado")
        self.assertEqual(fetch.call_count, 4)

    def test_quote_failure_keeps_manual_value(self):
        response = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "ITUB3", "quantity": "10", "manual_value": "420",
        })
        self.assertEqual(response.status_code, 200, response.json)
        with patch.object(portfolio, "fetch_fx", return_value=(Decimal("5.8"), "2026-12-15")), \
             patch.object(portfolio, "fetch_asset_quote", side_effect=ValueError("sem dados")):
            result = self.client.post("/api/quotes/refresh", json={})
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual(result.json["updated"], [])
        self.assertEqual(result.json["errors"], ["ITUB3: sem dados"])
        self.assertEqual(result.json["state"]["assets"][0]["value_brl"], "420.00")

    def test_old_dividend_table_migrates_without_losing_events(self):
        created = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "TEST3", "quantity": "10", "manual_value": "100",
        })
        asset_id = created.json["assets"][0]["id"]
        with portfolio.db_lock:
            conn = portfolio.db()
            conn.execute("DROP TABLE dividend_events")
            conn.execute("""
                CREATE TABLE dividend_events (
                    id INTEGER PRIMARY KEY,
                    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
                    source TEXT NOT NULL CHECK(source IN ('brapi', 'manual')),
                    label TEXT NOT NULL, record_date TEXT, payment_date TEXT,
                    rate TEXT NOT NULL, approved_on TEXT, fetched_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                INSERT INTO dividend_events(asset_id,source,label,record_date,payment_date,rate,fetched_at)
                VALUES (?,'manual','DIVIDENDO','2026-01-10','2026-01-20','0.5',?)
            """, (asset_id, portfolio.now()))
            conn.commit()
            portfolio.ensure_dividend_schema(conn)
            portfolio.ensure_dividend_schema(conn)
            self.assertEqual(conn.execute("SELECT source,rate FROM dividend_events").fetchone()[:], ("manual", "0.5"))
            conn.execute("""
                INSERT INTO dividend_events(asset_id,source,label,record_date,payment_date,rate,fetched_at)
                VALUES (?,'dados_b3','JCP','2026-02-10','2026-02-20','0.2',?)
            """, (asset_id, portfolio.now()))
            conn.commit()

    def test_demo_is_fictitious_in_memory_and_does_not_touch_real_portfolio(self):
        real = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "PRIV3", "quantity": "10",
            "manual_value": "100", "manual_score": 5,
        })
        self.assertEqual(real.status_code, 200, real.json)
        original_bytes = portfolio.DB_PATH.read_bytes()

        started = self.client.post("/api/demo/start", json={})
        self.assertEqual(started.status_code, 200, started.json)
        self.assertTrue(self.client.get("/api/status").json["demo"])
        demo = self.client.get("/api/state").json
        tickers = {asset["ticker"] for asset in demo["assets"]}
        self.assertIn("SOLR3", tickers)
        self.assertNotIn("PRIV3", tickers)
        self.assertEqual(sum(Decimal(item["target"]) for item in demo["categories"]), 100)
        dividends = self.client.get("/api/dividends").json
        self.assertEqual(len(dividends["monthly"]), 12)
        april = dividends["monthly"][3]
        self.assertEqual(april["estimated_gross"], "31.50")
        self.assertEqual(april["by_asset"], [{"asset_id": next(asset["id"] for asset in demo["assets"] if asset["ticker"] == "SOLR3"), "ticker": "SOLR3", "estimated_gross": "31.50", "future_gross": "0.00"}])
        june = dividends["monthly"][5]
        self.assertEqual(june["estimated_gross"], "23.60")
        self.assertEqual({item["ticker"]: item["estimated_gross"] for item in june["by_asset"]},
                         {"NORTE3": "9.60", "SOLR3": "14.00"})
        self.assertEqual(dividends["monthly"][11]["estimated_gross"], "15.00")
        fake_id = next(asset["id"] for asset in demo["assets"] if asset["ticker"] == "SOLR3")
        simulation = self.client.post("/api/simulate", json={"contribution": "12000"})
        self.assertEqual(simulation.status_code, 200, simulation.json)

        with patch.object(portfolio, "fetch_json", side_effect=AssertionError("network")):
            self.assertEqual(self.client.post("/api/quotes/refresh", json={}).status_code, 200)
            self.assertEqual(self.client.post("/api/dividends/refresh", json={}).status_code, 200)

        changed = self.client.post("/api/transactions", json={
            "asset_id": fake_id, "kind": "compra", "quantity": "2", "price": "27.50",
        })
        self.assertEqual(changed.status_code, 200, changed.json)
        self.assertEqual(next(asset["quantity"] for asset in changed.json["assets"] if asset["ticker"] == "SOLR3"), "72")

        self.assertEqual(self.client.post("/api/demo/end", json={}).status_code, 200)
        self.assertEqual(self.client.get("/api/state").status_code, 401)
        self.assertFalse(self.client.get("/api/status").json["demo"])
        self.assertEqual(portfolio.DB_PATH.read_bytes(), original_bytes)
        self.assertEqual(self.client.post("/api/unlock", json={"password": "uma senha longa de teste"}).status_code, 200)
        restored = {asset["ticker"] for asset in self.client.get("/api/state").json["assets"]}
        self.assertEqual(restored, {"PRIV3"})

    def test_demo_starts_without_creating_real_database(self):
        self.client.post("/api/lock", json={})
        portfolio.DB_PATH.unlink()
        self.assertEqual(self.client.post("/api/demo/start", json={}).status_code, 200)
        self.assertFalse(portfolio.DB_PATH.exists())
        self.assertFalse(self.client.get("/api/status").json["exists"])
        self.assertEqual(self.client.get("/api/state").status_code, 200)

    def test_database_is_encrypted_and_requires_password(self):
        raw = portfolio.DB_PATH.read_bytes()
        self.assertNotIn(b"SQLite format 3", raw[:100])
        self.assertNotIn(b"ROE historicamente", raw)
        self.client.post("/api/lock", json={})
        self.assertEqual(self.client.get("/api/state").status_code, 401)
        wrong = self.client.post("/api/unlock", json={"password": "outra senha muito longa"})
        self.assertEqual(wrong.status_code, 401)
        right = self.client.post("/api/unlock", json={"password": "uma senha longa de teste"})
        self.assertEqual(right.status_code, 200)
        self.assertEqual(self.client.get("/api/state").status_code, 200)

    def test_unlock_in_another_tab_keeps_existing_session(self):
        another = portfolio.app.test_client()
        response = another.post("/api/unlock", json={"password": "uma senha longa de teste"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/state").status_code, 200)
        self.assertEqual(another.get("/api/state").status_code, 200)

    def test_score_belongs_to_each_asset(self):
        state = self.client.get("/api/state").json
        questions = [q for q in state["questions"] if q["group_name"] == "cerrado"]
        answers = {str(q["id"]): index < 9 for index, q in enumerate(questions)}
        response = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "TEST3", "quantity": "27",
            "manual_value": "270", "answers": answers,
        })
        self.assertEqual(response.status_code, 200, response.json)
        asset = response.json["assets"][0]
        self.assertEqual(asset["score"], 5)
        self.assertEqual(asset["score_source"], "perguntas")
        self.assertEqual(asset["value_brl"], "270.00")

    def test_targets_and_simulation_respect_budget(self):
        bad = self.client.put("/api/settings", json={"targets": {c[0]: "1" for c in portfolio.CATEGORIES}})
        self.assertEqual(bad.status_code, 400)
        targets = {c[0]: "0" for c in portfolio.CATEGORIES}
        targets["acoes_nacionais"] = "100"
        self.assertEqual(self.client.put("/api/settings", json={"targets": targets}).status_code, 200)
        for ticker, score in [("TEST3", 5), ("OUTR3", 3)]:
            response = self.client.post("/api/assets", json={
                "category": "acoes_nacionais", "ticker": ticker, "quantity": "10",
                "manual_value": "100", "manual_score": score,
            })
            self.assertEqual(response.status_code, 200, response.json)
        response = self.client.post("/api/simulate", json={"contribution": "100"})
        self.assertEqual(response.status_code, 200, response.json)
        result = response.json
        self.assertLessEqual(float(result["spent"]), 100)
        self.assertEqual(round(float(result["spent"]) + float(result["remainder"]), 2), 100)
        self.assertTrue(all(float(item["quantity"]).is_integer() for item in result["suggestions"]))

    def test_import_brazilian_money_and_keep_value_after_purchase(self):
        imported = self.client.post("/api/import", json={
            "text": "classe;código;quantidade;valor em BRL;nota\nAções Nacionais;TEST3;10;R$ 1.234,50;5"
        })
        self.assertEqual(imported.status_code, 200, imported.json)
        asset = imported.json["assets"][0]
        self.assertEqual(asset["value_brl"], "1234.50")
        trade = self.client.post("/api/transactions", json={
            "asset_id": asset["id"], "kind": "compra", "quantity": "1", "price": "100",
        })
        self.assertEqual(trade.status_code, 200, trade.json)
        self.assertEqual(trade.json["assets"][0]["value_brl"], "1334.50")
        self.assertEqual(trade.json["assets"][0]["quantity"], "11")

    def test_register_suggested_reit_purchase_in_brl(self):
        imported = self.client.post("/api/import", json={
            "text": "classe;código;quantidade;valor em BRL;nota\nREITs;EQIX;0.2917;1646,23;2"
        })
        self.assertEqual(imported.status_code, 200, imported.json)
        asset = imported.json["assets"][0]
        response = self.client.post("/api/transactions", json={
            "asset_id": asset["id"], "kind": "compra", "quantity": "0.1217", "price_brl": "5643.58",
        })
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["registered_value_brl"], "686.82")
        self.assertEqual(response.json["assets"][0]["quantity"], "0.4134")
        self.assertEqual(response.json["transactions"][0]["currency"], "BRL")
        self.assertEqual(response.json["assets"][0]["value_brl"], "2333.05")

    def test_auvp_reference_for_twelve_thousand_reais(self):
        rows = {
            "acoes_nacionais": [
                ("ITUB3", "3127.98", "42.27", 11), ("EGIE3", "684.99", "25.37", 5),
                ("PSSA3", "492.72", "41.06", 3), ("SAPR3", "1085.76", "7.54", 5),
                ("PRIO3", "278.50", "55.70", 1), ("MDIA3", "970.83", "15.41", 7),
                ("FLRY3", "2314.41", "21.63", 7),
            ],
            "reits": [
                ("EQIX", "1646.23", "5643.58", 2), ("PLD", "1556.62", "733.29", 2),
                ("O", "4023.93", "341.12", 6),
            ],
            "criptomoedas": [
                ("ADA", "85.51", "0.690257", 1), ("BTC", "1963.37", "258848.40", 8),
            ],
        }
        assets = [
            {"id": index, "category": category, "ticker": ticker, "value_brl": value,
             "price_brl": price, "score": score}
            for index, (category, ticker, value, price, score) in enumerate(
                ((category, *item) for category, items in rows.items() for item in items), 1)
        ]
        values = {
            "acoes_internacionais": "69522.28", "acoes_nacionais": "8955.19",
            "fundos_imobiliarios": "0", "reits": "7226.78", "criptomoedas": "2048.88",
            "renda_fixa": "63861.67", "renda_fixa_internacional": "0",
        }
        targets = {key: target for key, _, target in portfolio.CATEGORIES}
        categories = [{"id": key, "name": key, "target": targets[key], "value": value}
                      for key, value in values.items()]
        result = portfolio.simulate({"assets": assets, "categories": categories,
                                     "total": "151614.80", "missing_values": []}, Decimal("12000"))
        suggestions = {item["ticker"]: item for item in result["suggestions"]}
        expected = {
            "ITUB3": "1099.02", "EGIE3": "1217.76", "PSSA3": "656.96",
            "SAPR3": "829.40", "PRIO3": "55.70", "MDIA3": "1710.51",
            "FLRY3": "367.71", "EQIX": "686.87", "PLD": "776.48",
            "O": "2975.38", "ADA": "316.80", "BTC": "1255.08",
        }
        for ticker, reference in expected.items():
            with self.subTest(ticker=ticker):
                self.assertLess(abs(Decimal(suggestions[ticker]["value"]) - Decimal(reference)),
                                Decimal("0.25"))
        self.assertLess(abs(Decimal(result["spent"]) - Decimal("11947.67")), Decimal("0.50"))
        self.assertLessEqual(Decimal(result["spent"]), Decimal("12000"))

    def test_import_pasted_markdown_table(self):
        markdown = """| Percentual(%) p/ tipo | Nota | Quantidade | Ultima atualização | Ação | | |
| --- | --- | --- | --- | --- | --- | --- |
| Ações Internacionais | ABC | R$ 1.234,50 | 80% | 7 | 2.9977 | N/A | svgEditar |
| REITs | XYZ | R$ 25,00 | 20% | 2 | 0.5 | N/A | svgEditar |
"""
        response = self.client.post("/api/import", json={"text": markdown})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(len(response.json["assets"]), 2)
        self.assertEqual(response.json["total"], "1259.50")

    def test_dividend_migration_uses_2026_position_and_future_trades(self):
        created = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "TEST3", "quantity": "74", "manual_value": "740",
        })
        asset_id = created.json["assets"][0]["id"]
        with portfolio.db_lock:
            portfolio.db().executescript("""
                DROP TABLE dividend_events;
                DROP TABLE dividend_position_changes;
                DROP TABLE dividend_positions;
            """)
        self.client.post("/api/lock", json={})
        self.assertEqual(self.client.post("/api/unlock", json={"password": "uma senha longa de teste"}).status_code, 200)
        for record_date, payment_date in [("2026-08-01", "2026-09-01"),
                                          ("2027-01-05", "2027-02-01"),
                                          ("2027-02-01", "2027-03-01"),
                                          ("2027-07-01", "2027-08-01")]:
            response = self.client.post("/api/dividends/manual", json={
                "asset_id": asset_id, "label": "DIVIDENDO", "record_date": record_date,
                "payment_date": payment_date, "rate": "0,50",
            })
            self.assertEqual(response.status_code, 200, response.json)
        for kind, quantity, traded_at in [("compra", "10", "2027-01-10T12:00:00+00:00"),
                                          ("venda", "4", "2027-06-10T12:00:00+00:00")]:
            response = self.client.post("/api/transactions", json={
                "asset_id": asset_id, "kind": kind, "quantity": quantity, "price": "10",
                "traded_at": traded_at,
            })
            self.assertEqual(response.status_code, 200, response.json)
        report_2026 = self.client.get("/api/dividends?year=2026").json
        self.assertEqual(report_2026["events"][0]["eligible_quantity"], "74")
        self.assertEqual(report_2026["summary"]["estimated_gross"], "37.00")
        report_2027 = self.client.get("/api/dividends?year=2027").json
        quantities = {row["record_date"]: row["eligible_quantity"] for row in report_2027["events"]}
        self.assertEqual(quantities, {"2027-01-05": "74", "2027-02-01": "84", "2027-07-01": "80"})
        self.assertEqual(report_2027["summary"]["estimated_gross"], "119.00")

    def test_dividend_refresh_replaces_cache_without_duplicate_manual_events(self):
        created = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "TEST3", "quantity": "10", "manual_value": "100",
        })
        asset_id = created.json["assets"][0]["id"]
        with portfolio.db_lock:
            portfolio.db().execute("UPDATE dividend_positions SET as_of='2026-01-01' WHERE asset_id=?", (asset_id,))
            portfolio.db().commit()
        manual = self.client.post("/api/dividends/manual", json={
            "asset_id": asset_id, "label": "DIVIDENDO", "record_date": "2026-06-01",
            "payment_date": "2026-07-01", "rate": "0.20",
        })
        self.assertEqual(manual.status_code, 200, manual.json)
        payload = {"proventos": [
            {"tipo_acao": "ON", "tipo": "DIVIDENDO", "data_com": "2026-06-01",
             "data_pagamento": "2026-07-01", "valor": 0.2},
            {"tipo_acao": "ON", "tipo": "JCP", "data_com": "2026-09-01",
             "data_pagamento": "2026-10-01", "valor": 0.1},
            {"tipo_acao": "ON", "tipo": "RENDIMENTO", "data_com": "2026-10-01",
             "data_pagamento": "2026-11-01", "valor": 0.05},
            {"tipo_acao": "ON", "tipo": "JCP", "data_com": "2025-12-30",
             "data_pagamento": "2026-02-02", "valor": 0.4},
            {"tipo_acao": "PN", "tipo": "DIVIDENDO", "data_com": "2026-09-01",
             "data_pagamento": "2026-10-01", "valor": 9.0},
        ]}
        with patch.object(portfolio, "fetch_json", return_value=payload) as fetch:
            for _ in range(2):
                response = self.client.post("/api/dividends/refresh?year=2026", json={})
                self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(fetch.call_args.args[0], "https://dadosb3.com/empresas/TEST3/dividendos")
        report = self.client.get("/api/dividends?year=2026").json
        self.assertEqual(len(report["events"]), 4)
        self.assertEqual(report["summary"]["estimated_gross"], "3.50")
        self.assertEqual(report["summary"]["uncalculated_events"], 1)
        self.assertEqual(report["by_asset"][0]["uncalculated_events"], 1)
        self.assertEqual(report["by_asset"][0]["by_type"], {
            "DIVIDENDO": "2.00", "JCP": "1.00", "RENDIMENTO": "0.50",
        })
        self.assertEqual(sum(Decimal(report["by_asset"][0][field]) for field in (
            "past_payment_dates", "future_payments", "without_payment_date",
        )), Decimal(report["by_asset"][0]["estimated_gross"]))
        with patch.object(portfolio, "brazil_today", return_value="2026-08-01"):
            scheduled = self.client.get("/api/dividends?year=2026").json
        self.assertEqual(scheduled["monthly"][9]["by_asset"][0]["future_gross"], "1.00")
        self.assertEqual({event["source"] for event in report["events"]}, {"manual", "dados_b3"})
        with patch.object(portfolio, "fetch_json", side_effect=portfolio.urllib.error.URLError("offline")):
            self.assertEqual(self.client.post("/api/dividends/refresh?year=2026", json={}).status_code, 400)
        self.assertEqual(self.client.get("/api/dividends?year=2026").json["summary"]["estimated_gross"], "3.50")

    def test_issuer_payouts_fill_missing_fleury_installments_without_duplication(self):
        created = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "FLRY3", "quantity": "107", "manual_value": "100",
        })
        self.assertEqual(created.status_code, 200, created.json)
        with portfolio.db_lock:
            portfolio.db().execute("UPDATE dividend_positions SET as_of='2026-01-01'")
            portfolio.db().commit()
        b3_jcp = {"tipo_acao": "ON", "tipo": "JCP", "data_com": "2026-08-11",
                  "data_pagamento": "2026-09-28", "valor": 0.40073265756}
        with patch.object(portfolio, "fetch_json", return_value={"proventos": [b3_jcp]}):
            refreshed = self.client.post("/api/dividends/refresh?year=2026", json={})
        self.assertEqual(refreshed.status_code, 200, refreshed.json)
        report = self.client.get("/api/dividends?year=2026").json
        self.assertEqual(len(report["events"]), 3)
        self.assertEqual(report["summary"]["uncalculated_events"], 2)
        self.assertEqual(report["summary"]["estimated_gross"], "42.88")
        self.assertEqual(sum(event["source"] == "emissor" for event in report["events"]), 2)
        self.assertTrue(all(event["source_url"] for event in report["events"] if event["source"] == "emissor"))

        issuer_copy = {"tipo_acao": "ON", "tipo": "DIVIDENDO", "data_com": "2025-12-02",
                       "data_pagamento": "2026-05-05", "valor": 0.40365826606}
        with patch.object(portfolio, "fetch_json", return_value={"proventos": [b3_jcp, issuer_copy]}):
            refreshed = self.client.post("/api/dividends/refresh?year=2026", json={})
        self.assertEqual(refreshed.status_code, 200, refreshed.json)
        report = self.client.get("/api/dividends?year=2026").json
        self.assertEqual(len(report["events"]), 3)
        self.assertEqual(sum(event["source"] == "emissor" for event in report["events"]), 1)

    def test_manual_quantity_correction_changes_only_later_entitlements(self):
        created = self.client.post("/api/assets", json={
            "category": "acoes_nacionais", "ticker": "TEST3", "quantity": "10", "manual_value": "100",
        })
        asset_id = created.json["assets"][0]["id"]
        with portfolio.db_lock:
            portfolio.db().execute("UPDATE dividend_positions SET as_of='2026-01-01' WHERE asset_id=?", (asset_id,))
            portfolio.db().commit()
        with patch.object(portfolio, "now", return_value="2026-12-16T12:00:00+00:00"):
            edited = self.client.put(f"/api/assets/{asset_id}", json={"quantity": "12"})
        self.assertEqual(edited.status_code, 200, edited.json)
        for record_date in ("2026-06-01", "2026-12-20"):
            added = self.client.post("/api/dividends/manual", json={
                "asset_id": asset_id, "label": "JCP", "record_date": record_date,
                "payment_date": "2026-12-30", "rate": "0.10",
            })
            self.assertEqual(added.status_code, 200, added.json)
        report = self.client.get("/api/dividends?year=2026").json
        self.assertEqual({row["record_date"]: row["eligible_quantity"] for row in report["events"]},
                         {"2026-06-01": "10", "2026-12-20": "12"})


if __name__ == "__main__":
    unittest.main()
