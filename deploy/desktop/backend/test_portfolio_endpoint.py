import unittest
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, get_db
from main import app
from models import Ticket
from service import get_ticket_logs


class PortfolioIngestionEndpointTest(unittest.TestCase):
    """Cobre o contrato público de POST /tickets/from-portfolio."""

    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        self.db = SessionLocal()
        self.addCleanup(self.db.close)

        def override_get_db():
            try:
                yield self.db
            finally:
                pass

        app.dependency_overrides[get_db] = override_get_db
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def make_lead(self, **overrides):
        payload = {
            "requestId": "8a4f2f44-2c51-4f6f-9a1d-8bdf4f1e6d22",
            "nome": "Maria Silva",
            "telefone": "(83) 99999-1111",
            "email": "maria@example.com",
            "origem": "portfolio",
            "servicoInteresse": "Suporte remoto para computador lento",
            "mensagemOriginal": "Preciso de ajuda para revisar um notebook usado no trabalho.",
            "status": "novo",
            "linkOrigem": "https://jose-ivan-ti-portfolio.vercel.app/#duvida-rapida",
            "criadoEm": datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc).isoformat(),
            "proximoPasso": "Responder por e-mail e confirmar o melhor horário.",
        }
        payload.update(overrides)
        return payload

    def test_creates_ticket_from_valid_portfolio_lead(self):
        response = self.client.post("/tickets/from-portfolio", json=self.make_lead())

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["solicitante_setor"], "portfolio")
        self.assertEqual(body["prioridade"], "ALTA")
        self.assertEqual(body["status"], "ABERTO")
        self.assertIn("Lead do portfólio", body["titulo"])

    def test_reuses_ticket_for_repeated_request_id(self):
        first = self.client.post("/tickets/from-portfolio", json=self.make_lead())
        second = self.client.post(
            "/tickets/from-portfolio", json=self.make_lead(nome="Maria S.")
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(self.db.query(Ticket).count(), 1)

    def test_blocks_automation_lead_without_human_confirmation(self):
        response = self.client.post(
            "/tickets/from-portfolio",
            json=self.make_lead(origem="automacao", confirmedByHuman=False),
        )

        self.assertEqual(response.status_code, 403)
        self.assertIn("confirmação humana", response.json()["detail"])
        self.assertEqual(self.db.query(Ticket).count(), 0)

    def test_accepts_automation_lead_with_human_confirmation(self):
        response = self.client.post(
            "/tickets/from-portfolio",
            json=self.make_lead(origem="automacao", confirmedByHuman=True),
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["solicitante_setor"], "automacao")

    def test_rejects_closed_lead_status(self):
        response = self.client.post(
            "/tickets/from-portfolio", json=self.make_lead(status="perdido")
        )

        self.assertEqual(response.status_code, 422)
        self.assertIn("encerrado", response.json()["detail"])
        self.assertEqual(self.db.query(Ticket).count(), 0)

    def test_keeps_request_id_traceable_in_ticket_description(self):
        lead = self.make_lead()
        response = self.client.post("/tickets/from-portfolio", json=lead)

        self.assertEqual(response.status_code, 201)
        self.assertIn(f"Request ID: {lead['requestId']}", response.json()["descricao"])


class TicketLogAuditTest(unittest.TestCase):
    """Cobre o histórico de auditoria criado junto com o chamado."""

    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        self.db = SessionLocal()
        self.addCleanup(self.db.close)

        def override_get_db():
            try:
                yield self.db
            finally:
                pass

        app.dependency_overrides[get_db] = override_get_db
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_ticket_creation_records_first_log_entry(self):
        payload = {
            "titulo": "Impressora sem resposta",
            "descricao": "Impressora do setor parou de imprimir depois da atualização.",
            "prioridade": "MEDIA",
            "solicitante_nome": "João Souza",
            "solicitante_email": "joao@example.com",
            "solicitante_setor": "helpdesk",
        }
        response = self.client.post("/tickets", json=payload)

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(len(body["logs"]), 1)
        self.assertIn("Chamado criado", body["logs"][0]["mensagem"])

    def test_logs_are_returned_in_chronological_order(self):
        payload = {
            "titulo": "Rede instável no escritório",
            "descricao": "Queda de conexão intermitente durante a manhã.",
            "prioridade": "ALTA",
            "solicitante_nome": "Ana Lima",
            "solicitante_email": "ana@example.com",
            "solicitante_setor": "helpdesk",
        }
        created = self.client.post("/tickets", json=payload).json()
        ticket_id = created["id"]

        logs = get_ticket_logs(self.db, ticket_id)

        self.assertGreaterEqual(len(logs), 1)
        timestamps = [log.created_at for log in logs]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertEqual(logs[0].ticket_id, ticket_id)


if __name__ == "__main__":
    unittest.main()
