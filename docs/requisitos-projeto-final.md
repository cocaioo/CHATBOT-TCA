# Requisitos do projeto final: Aplicação Web de Resumo de Documentos

Requisitos do enunciado do projeto final e onde cada um está implementado. Situação em
**07/12/2026**, branch `dev`.

> Os documentos `requisitos.md`, `elicitação dos requisitos.md` e `resumo-implementacao.md` desta
> pasta são do **primeiro trabalho** (o chatbot) e ficam só como histórico.

## Resumo

| Parte | Situação |
|---|---|
| Backend (RF-001 a RF-005, RF-TEC-001, RF-TEC-002) | ✅ Implementado e testado (`pytest`: 156 testes) |
| Frontend (RF-006) | ⏳ Em andamento, issues #16, #17 e #18. O backend já tem todas as rotas que as telas usam |
| Infraestrutura (INF-001 a INF-003) e deploy | ⏳ Issues #11 e #19. Em 07/12/2026 o servidor público ainda rodava o chat do primeiro trabalho |

## 2. Especificações funcionais

### RF-001: Registro e login de usuários (issue #6)

| Item do enunciado | Implementação |
|---|---|
| Campos obrigatórios: nome completo, username, senha, email | `POST /auth/registro` (formulário `multipart/form-data`) |
| Campos opcionais: imagem de perfil, descrição | `descricao` e `imagem` no cadastro; `PATCH /usuarios/eu` e `PUT`/`GET`/`DELETE /usuarios/eu/imagem` |
| Data de criação automática | Coluna `criado_em`, preenchida pelo banco |
| Proteção de dados sensíveis e controle de acesso | Senha com Argon2id, sessão no servidor com cookie `HttpOnly`/`Secure`/`SameSite=Lax`, banco guarda só o hash do token; rotas protegidas por `obter_usuario_atual` (`401` sem login) |

Código: `app/auth.py`, `app/rotas_auth.py`. Testes: `tests/test_auth.py`.

### RF-002: Upload de documentos PDF (issue #8)

| Item do enunciado | Implementação |
|---|---|
| Tamanho máximo de 50 MB por arquivo | `POST /arquivos`, lido em pedaços direto para o disco; acima de 50 MB responde `413` |
| Validação de formato (.pdf) | Pelo conteúdo (começa com `%PDF-`), não pelo nome; senão `415` |
| Armazenamento seguro com controle de acesso por usuário | Nome no disco gerado pelo servidor; só o dono consulta, baixa ou exclui (`404` para os outros); cota de 500 MB por usuário |

Código: `app/rotas_arquivos.py`. Testes: `tests/test_arquivos.py`.

### RF-003: Listagem e seleção de arquivos (issue #10)

| Item do enunciado | Implementação |
|---|---|
| Seleção individual e múltipla | `POST /resumos/arquivo` (um PDF) e `POST /resumos/integrado` (2 a 10 PDFs); `obter_arquivos_do_usuario` valida a seleção inteira numa consulta |
| Visualização de todos os arquivos do usuário (opcional) | `GET /arquivos` (páginas de 10, com o uso da cota), `GET /arquivos/{id}`, `GET /arquivos/{id}/pdf` e `DELETE /arquivos/{id}` |

### RF-004: Resumo de arquivo único (issue #13)

| Item do enunciado | Implementação |
|---|---|
| Seleção de arquivo PDF | `POST /resumos/arquivo` com `arquivo_id` |
| Geração de resumo utilizando LLM | Texto extraído com `pypdf`, análise prévia (`app/analise_pdf.py`) e Gemini 3.1 Flash-Lite |
| Armazenamento do resumo gerado | Tabela `resumos`; consulta, listagem, exclusão e download em PDF (`GET /resumos/{id}/pdf`); o resumo continua disponível se o PDF for excluído |
| Melhoria (#33): nível de detalhamento e regerar | `detalhamento` (`breve`, `padrao`, `detalhado`) ajusta a faixa de palavras e a profundidade; `POST /resumos/{id}/regerar` gera de novo com outras opções e substitui o resumo (mesmo id) |

Código: `app/rotas_resumos.py`, `app/analise_pdf.py`, `app/pdf_resumo.py`. Testes: `tests/test_resumos.py`, `tests/test_analise_pdf.py` e os de qualidade (`tests/test_qualidade.py`, com o Gemini de verdade).

### RF-005: Resumo integrado de múltiplos arquivos (issue #14)

| Item do enunciado | Implementação |
|---|---|
| Seleção de múltiplos arquivos PDF | `POST /resumos/integrado` com `arquivo_ids` (2 a 10, sem repetição) |
| Geração de resumo consolidado | Uma seção por documento e uma síntese com concordâncias, diferenças e contradições, indicando de qual documento vem cada informação |
| Armazenamento do resumo integrado | Mesma tabela `resumos`, com as origens na ordem da seleção (`resumos_arquivos`) |
| Melhoria (#33): documentos relacionados | Com `relacionados` = `true` (ex.: relatórios de meses diferentes do mesmo comércio), o prompt `PROMPT_INTEGRADO_RELACIONADOS` faz a leitura conjunta: pontos por tema, evolução entre os documentos e o quadro geral, nas três faixas (direta, Map-Reduce e Janela Estrutural) |

### RF-006: Interface principal pós-autenticação (issues #16, #17 e #18)

| Item do enunciado | Backend | Frontend |
|---|---|---|
| Menu de navegação | — | ⏳ #16 e #18 |
| Edição de perfil do usuário | ✅ `PATCH /usuarios/eu`, `PUT /usuarios/eu/senha`, `/usuarios/eu/imagem` | ⏳ #16 |
| Acesso rápido a upload e listagem de arquivos | ✅ `/arquivos` | ⏳ #17 |
| Visualização de documentos e resumos | ✅ `GET /arquivos/{id}/pdf`, `GET /resumos`, `GET /resumos/{id}`, `GET /resumos/{id}/pdf` | ⏳ #17 e #18 |

## 3. Especificações técnicas

| Requisito | Implementação |
|---|---|
| Backend: Python, framework web, integração com LLM | Python 3 + FastAPI + SQLAlchemy assíncrono |
| Frontend: framework moderno ou template engine | Páginas estáticas em `app/static/` (#16 a #18) |
| RF-TEC-001: escolha de LLM, API apropriada, tratamento de erros | Gemini 3.1 Flash-Lite pelo SDK oficial `google-genai` (`app/llm.py`); novas tentativas em falhas temporárias; `502`, `503` e `504` com mensagem clara; a aplicação não inicia sem chave |
| RF-TEC-002: banco para usuários e metadados, armazenamento seguro dos PDFs, gestão dos resumos | PostgreSQL (`usuarios`, `sessoes_usuario`, `arquivos`, `resumos`, `resumos_arquivos`); PDFs em `dados/pdfs/` com nome gerado pelo servidor |

## 4. Infraestrutura AWS (issues #11 e #19)

| Requisito | Situação |
|---|---|
| INF-001: VPC dedicada, subnets e rotas | A cargo da infraestrutura |
| INF-002: grupos de segurança (80/443 abertas, SSH restrito) | Documentado no README, seção 9 ("Acesso SSH") |
| INF-003: EC2 com acesso público | `t3.micro` em https://13.58.162.232. Falta publicar a `dev` atual (#11 e #19) |

## 5. Critérios de aceitação

| Critério | Situação |
|---|---|
| Registro e login | ✅ Backend |
| Upload de PDF até 50 MB | ✅ Backend (teste com exatamente 50 MB e com 50 MB + 1 byte) |
| Listagem de arquivos do usuário | ✅ Backend |
| Resumo individual | ✅ Backend |
| Resumo múltiplo | ✅ Backend |
| Dashboard acessível após login | ⏳ Frontend |
| Edição de perfil | ✅ Backend · ⏳ Frontend |
| Aplicação implantada na EC2, acesso via Internet, LLM operacional | ⏳ Deploy da `dev` atual (#19) |
| Tempo de resposta do resumo abaixo de 30 s (seção 7) | ✅ De 6 a 16 s nas medições com o Gemini de verdade, incluindo PDFs de 300 páginas e integrados de 10 PDFs (README, seção 7, "Tempo de resposta") |
