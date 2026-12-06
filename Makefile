# =============================================================================
# Makefile — VAT Reconciliation & Risk Analytics
# -----------------------------------------------------------------------------
# Atalhos para executar o projeto do zero.
#
# Credenciais:
#   * Os scripts Python leem o `.env` da raiz (DB_HOST, DB_PORT, DB_USER,
#     DB_PASSWORD, DB_NAME).
#   * Uma variável de ambiente tem prioridade sobre o `.env`, por isso também
#     funciona: `DB_PASSWORD=... make all`.
#   * Se `DB_PASSWORD` for passada ao make, é exportada para os subprocessos;
#     caso contrário, é o Python que lê o `.env`.
#
# Requisito: MySQL 8+ (as views usam CTEs com `WITH`).
# =============================================================================

PYTHON ?= python3
PIP    ?= $(PYTHON) -m pip
PYTEST ?= $(PYTHON) -m pytest

# Exporta a password apenas quando foi fornecida no ambiente/linha de comandos.
# Não exportar uma variável vazia, para não impedir o load_dotenv de ler o .env.
ifneq ($(strip $(DB_PASSWORD)),)
export DB_PASSWORD
endif

.PHONY: install validate load-db vat-sim test all

# Instala as dependências Python do requirements.txt.
install:
	$(PIP) install -r requirements.txt

# Valida a qualidade dos CSVs e gera docs/data_quality.md (Pandas).
validate:
	$(PYTHON) src/load_validate.py

# Cria/recria o star schema no MySQL e carrega dimensões e fatos.
load-db:
	$(PYTHON) src/load_mysql.py

# Gera a simulação de IVA da UE com seed fixa e carrega as tabelas sintéticas.
vat-sim:
	$(PYTHON) src/synthetic_vat.py --seed 42

# Corre a suite completa de testes automatizados.
test:
	$(PYTEST) -v

# Pipeline completo: validar -> carregar MySQL -> simular IVA -> testar.
all: validate load-db vat-sim test
