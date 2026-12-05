# Chatbot TCA

Chatbot multiusuário com histórico persistente por conversa, feito em Python (FastAPI +
PostgreSQL) e usando o modelo **Gemini 3.1 Flash-Lite**, do Google. A interface é a própria API, usada pela
documentação **Swagger**. O enunciado está em `docs/requisitos.md`, e os requisitos e decisões
do projeto em `docs/elicitação dos requisitos.md`. Arquivos de infraestrutura (banco local e
implantação no EC2) ficam em `infra/`.

## Acesso público

A aplicação está publicada no AWS EC2. O uso é o mesmo descrito neste README, trocando
`http://localhost:8001` pelo endereço público:

| O quê | Endereço |
|---|---|
| Documentação interativa (Swagger) | https://13.58.162.232/docs |
| Verificação de funcionamento | https://13.58.162.232/saude |

O acesso público exige HTTPS, porque o cookie de sessão só trafega por conexões seguras. O
certificado é emitido pela Let's Encrypt para o endereço IP da instância.

Como o servidor está montado e como mantê-lo: [seção 9](#9-servidor-aws-ec2).

## Por que Gemini 3.1 Flash-Lite

| Característica | Por que importa neste projeto |
|---|---|
| Executado como serviço pelo Google | O servidor da aplicação não precisa de GPU nem de memória para o modelo: uma instância EC2 pequena basta. |
| Menor custo da linha Flash | O crédito pré-pago é de só R$ 30; o 2.5 Flash, escolhido antes, foi bloqueado pelo Google para novos usuários. |
| Linha "Flash": foco em baixa latência | Respostas rápidas, compatíveis com as metas de tempo até o primeiro trecho (TTFT). |
| Escala com vários usuários | O processamento acontece na infraestrutura do Google, não numa CPU compartilhada. |
| Qualidade superior a modelos pequenos locais | Na avaliação, o Qwen 3 local (0.6B e 1.7B) errou fatos simples; a qualidade das respostas é critério de avaliação. |
| Multilíngue, incluindo português | Idioma das perguntas e respostas. |
| Raciocínio ajustável (*thinking budget*) | Desligado por padrão, para o primeiro trecho chegar mais cedo. |
| SDK oficial em Python (`google-genai`) | Streaming assíncrono, integrado ao FastAPI. |
| Citado no enunciado | O enunciado lista o Google Gemini como opção de modelo. |

Justificativas completas e histórico da escolha: `docs/elicitação dos requisitos.md`, seção 9,
decisão 8.

## Sumário

1. [Pré-requisitos](#1-pré-requisitos)
2. [Rodando localmente](#2-rodando-localmente)
3. [Usando a API pelo Swagger](#3-usando-a-api-pelo-swagger)
4. [Configurando o modelo](#4-configurando-o-modelo)
5. [Rodando os testes](#5-rodando-os-testes)
6. [Configurações](#6-configurações)
7. [Referência da API](#7-referência-da-api)
8. [Problemas comuns](#8-problemas-comuns)
9. [Servidor (AWS EC2)](#9-servidor-aws-ec2)

## 1. Pré-requisitos

| Ferramenta | Para quê | Obrigatório? |
|---|---|---|
| Python 3.12 ou superior | Rodar a aplicação | Sim |
| Docker Desktop (ou Docker no Linux) | Rodar o PostgreSQL | Sim |
| Git | Baixar o projeto | Sim |
| Chave de API do Gemini | Acessar o modelo | Sim, para usar a aplicação; os testes automatizados não precisam |

## 2. Rodando localmente

Todos os comandos são executados na pasta do projeto.

### 2.1 Subir o banco de dados

Com o Docker Desktop aberto:

```bash
docker compose -f infra/docker-compose.yml up -d --wait
```

Isso cria um PostgreSQL acessível só pela sua máquina, em `127.0.0.1:5434`, com dois bancos:
`chatbot` (aplicação) e `chatbot_test` (testes automatizados). Os dados ficam num volume do Docker
e sobrevivem a reinícios. Para desligar: `docker compose -f infra/docker-compose.yml down`. Para
desligar **e apagar os dados**: `docker compose -f infra/docker-compose.yml down -v`.

### 2.2 Criar o ambiente virtual e instalar as dependências

**Windows (PowerShell):**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

Isso só precisa ser feito uma vez. Nas próximas vezes, basta ativar o ambiente (segunda linha).

### 2.3 Criar o arquivo de configuração

```bash
cp .env.example .env        # PowerShell: Copy-Item .env.example .env
```

Depois, abra o `.env` e preencha `GEMINI_API_KEY` com sua chave (veja a
[seção 4](#4-configurando-o-modelo)).

O `.env` não é versionado: nunca coloque a chave em outro arquivo, nem a compartilhe no GitHub.

### 2.4 Iniciar a aplicação

```bash
uvicorn app.main:app --port 8001
```

Abra **http://localhost:8001/** para conversar pela interface web ou
**http://localhost:8001/docs** para acessar o Swagger. Para parar, use `Ctrl+C`.

O painel público em **http://localhost:8001/monitoramento** mostra CPU, memória, swap e disco,
com atualização a cada cinco segundos. Os gráficos mantêm apenas as leituras desta página;
as métricas de GPU e da infraestrutura do Gemini não estão disponíveis. O painel também
mostra informações da máquina; na EC2, o nome vem da tag `Name` quando o acesso a tags no
IMDS estiver habilitado. Habilitar essa opção permite que processos locais leiam as tags.

## 3. Usando a API pelo Swagger

1. Abra http://localhost:8001/docs.
2. Em **`POST /conversa/mensagens`**, clique em *Try it out*, escreva a pergunta e clique em
   *Execute*:
   ```json
   {"pergunta": "Qual a capital da França?"}
   ```
3. Em **`GET /conversa`**, clique em *Try it out* e *Execute* para ver o histórico.

Como funciona a sessão:

- Na primeira requisição, a aplicação cria uma conversa e um **cookie de sessão**. O navegador o
  guarda e o envia sozinho, então não é preciso copiar nenhum ID.
- **Cada navegador tem uma única conversa.** Todas as abas do mesmo navegador compartilham a
  conversa. Para simular outro usuário, use outro navegador ou uma janela anônima.
- A conversa é **apagada após 1 hora sem atividade**. Depois disso, uma nova é criada
  automaticamente.

A resposta da pergunta chega em partes (SSE), mas o Swagger só a exibe completa, ao final.

Para começar outra conversa, execute **`POST /conversa/nova`** no Swagger. A resposta
contém um histórico vazio e substitui o cookie de sessão. O histórico anterior permanece
no banco até a limpeza após uma hora de inatividade, mas não pode mais ser consultado
com o novo cookie. Uma resposta em andamento é interrompida: o stream anterior recebe
o evento SSE `interrompido`, quando ainda estiver conectado; a pergunta permanece no
histórico anterior e a resposta parcial não é salva. O provedor ainda pode contabilizar
parte da chamada interrompida.

As respostas JSON de `GET /conversa` e `POST /conversa/nova` incluem `id_sessao` e
`mensagens`. O mesmo UUID aparece no cabeçalho `X-Id-Sessao` e no cookie de sessão;
quem possuir esse UUID pode acessar a conversa enquanto ela estiver ativa.

Se o banco já existia antes desta funcionalidade, pare a aplicação e execute uma vez a
migração abaixo em cada banco existente, inclusive o de testes se utilizado:

```powershell
Get-Content -Raw infra/migracao-geracao-id.sql | docker exec -i chatbot-tca-db-1 psql -U chatbot -d chatbot
Get-Content -Raw infra/migracao-geracao-id.sql | docker exec -i chatbot-tca-db-1 psql -U chatbot -d chatbot_test
```

Em outro ambiente PostgreSQL, execute `infra/migracao-geracao-id.sql` com `psql` apontando
para o banco correspondente. Bancos novos recebem a coluna automaticamente na criação.

## 4. Configurando o modelo

A aplicação usa o **Gemini 3.1 Flash-Lite** pelo SDK oficial do Google (`google-genai`).

### 4.1 Gerar a chave

1. Acesse o **Google AI Studio** (https://aistudio.google.com/apikey) com uma conta Google.
2. Crie uma chave de API.
3. Cole-a no `.env`:

```ini
LLM_PROVEDOR=gemini
GEMINI_API_KEY=<sua chave, sem aspas>
LLM_MODELO=gemini-3.1-flash-lite
```

4. Reinicie a aplicação.

A chave dá acesso à sua cota no Google: não a coloque em nenhum arquivo versionado, nem a envie
por mensagens.

### 4.2 Limites de uso

O plano gratuito da API do Gemini tem limites de requisições por minuto e por dia. Em 14/11/2026,
o limite verificado para o `gemini-2.5-flash` foi de **5 requisições por minuto**. Cada pergunta
usa uma requisição, e a atualização periódica do resumo da conversa, outra. Ao ultrapassar o
limite, a API recusa novas chamadas por alguns segundos (erro 429), e a aplicação responde com o
evento `erro`. Consulte os limites atuais da sua conta no Google AI Studio, principalmente antes
de demonstrações ou testes com vários usuários.

No projeto da equipe, o faturamento **pré-pago** está ativado (créditos de R$ 30, sem recarga
automática), o que remove o limite de 5 por minuto. Quando o crédito acabar, a API para de
responder e a aplicação passa a devolver o evento `erro`, sem cobrança adicional.

### 4.3 Raciocínio do modelo

O Gemini pode "pensar" antes de responder, o que atrasa o primeiro trecho da resposta.
Por padrão a aplicação desliga esse modo (`LLM_ORCAMENTO_RACIOCINIO=0`). Para deixar o modelo
decidir quanto pensar, use `-1`.

### 4.4 Modelo simulado (testes)

```ini
LLM_PROVEDOR=falso
```

Não chama nenhum serviço: apenas repete a pergunta. É o que os testes automatizados usam, para
rodar sem chave nem internet.

## 5. Rodando os testes

Com o banco no ar (seção 2.1) e o ambiente virtual ativado:

```bash
pytest
```

Os testes usam o banco `chatbot_test`, que é recriado a cada teste, e o modelo simulado. Eles não
tocam nos dados da aplicação nem chamam nenhum serviço externo.

## 6. Configurações

Todas são lidas do `.env` (ou de variáveis de ambiente).

| Variável | Padrão | Descrição |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://chatbot:chatbot@localhost:5434/chatbot` | Conexão com o PostgreSQL |
| `COOKIE_SECURE` | `true` | Envia o cookie só por HTTPS. Deixe `true` em produção |
| `LLM_PROVEDOR` | `gemini` | `gemini` ou `falso` (simulado, usado nos testes) |
| `GEMINI_API_KEY` | vazio | Chave da API do Gemini (obrigatória com `gemini`) |
| `LLM_MODELO` | `gemini-3.1-flash-lite` | Nome do modelo |
| `LLM_ORCAMENTO_RACIOCINIO` | `0` | Tokens de raciocínio: `0` desliga, `-1` automático |
| `LLM_TIMEOUT_SEGUNDOS` | `90` | Tempo máximo de espera pelo modelo |
| `PROMPT_SISTEMA` | assistente em português | Instrução de sistema enviada ao modelo |
| `RESUMO_MAX_PAGINAS` | `300` | Páginas do PDF lidas para gerar um resumo |
| `RESUMO_MAX_ARQUIVOS` | `10` | PDFs por resumo integrado |
| `RESUMO_MAX_CARACTERES` | `400000` | Caracteres do texto extraído enviados ao modelo (por resumo, somando todos os PDFs) |
| `RESUMO_EXTRACAO_MAX_SEGUNDOS` | `30` | Tempo máximo de extração do texto, por resumo; o que já foi lido é resumido |
| `EXTRACAO_PDF_SIMULTANEAS` | `2` | Extrações de texto de PDF ao mesmo tempo; as demais esperam na fila |
| `RESUMO_FILA_MAX_SEGUNDOS` | `30` | Espera máxima na fila de extração; depois disso, `503` |

## 7. Referência da API

| Endpoint | Descrição |
|---|---|
| `GET /conversa` | Histórico da conversa. Cria a conversa se ainda não existir. |
| `POST /conversa/mensagens` | Envia `{"pergunta": "..."}`. A resposta chega por SSE. |
| `POST /conversa/nova` | Começa outra conversa (troca o cookie) e interrompe a resposta em andamento. |
| `GET /saude` | Verifica se a aplicação está no ar. |
| `GET /api/metricas` | Última amostra pública de CPU, memória, swap e disco da máquina. |
| `GET /api/instancia` | Nome e tipo da EC2, sistema operacional, arquitetura e início da máquina. |

`POST /conversa/mensagens` responde com `text/event-stream`, com os eventos:

| Evento | Conteúdo | Quando |
|---|---|---|
| `trecho` | `{"texto": "..."}` | A cada parte da resposta |
| `fim` | `{"mensagem_id": 123}` | Ao concluir |
| `erro` | `{"detail": "..."}` | Se o modelo falhar |
| `interrompido` | `{}` | Se `POST /conversa/nova` for chamado durante a resposta |

Respostas de erro:

| Código | Motivo |
|---|---|
| `409` | Ainda há uma resposta em geração nesta conversa. Aguarde e envie de novo. |
| `422` | Pergunta vazia ou com mais de 4000 caracteres. |

### Autenticação e perfil (RF-001)

A sessão de login fica no cookie `sessao_usuario` (`HttpOnly`, `Secure`, `SameSite=Lax`, válido
por 7 dias), separado do cookie da conversa. O servidor guarda só o hash SHA-256 do token, e as
senhas são guardadas com Argon2id
(parâmetros da OWASP: 19 MiB por hash, no máximo 2 hashes ao mesmo tempo, configurável por
`HASH_SENHA_SIMULTANEOS`). Um novo login no mesmo navegador revoga a sessão anterior. Erros de
validação (`422`) não devolvem os valores enviados, para não ecoar senhas. Rotas de perfil sem
login respondem `401`.

| Endpoint | Descrição |
|---|---|
| `POST /auth/registro` | Cadastra e já entra logado. Obrigatórios: `nome_completo`, `username`, `email`, `senha` (mín. 8). Opcional: `descricao`. `409` se username ou email já existir. |
| `POST /auth/login` | `{"login": "<username ou email>", "senha": "..."}`. `401` com mensagem única para usuário inexistente ou senha errada. |
| `POST /auth/logout` | Encerra a sessão no servidor e apaga o cookie. |
| `GET /auth/eu` | Dados do usuário logado (nunca inclui a senha). |
| `PATCH /usuarios/eu` | Edita `nome_completo`, `username`, `email` ou `descricao`; só os campos enviados mudam. |
| `PUT /usuarios/eu/senha` | `{"senha_atual", "senha_nova"}`. Encerra as sessões dos outros dispositivos. |
| `PUT /usuarios/eu/imagem` | Envia a imagem de perfil (campo `arquivo`, PNG, JPEG ou WebP, até 2 MB). |
| `GET /usuarios/eu/imagem` | Baixa a imagem de perfil. `404` se não houver. |
| `DELETE /usuarios/eu/imagem` | Remove a imagem de perfil. |

As imagens ficam em `dados/imagens_perfil/` (configurável por `DIRETORIO_DADOS`), com nome gerado
pelo servidor e tipo conferido pelo conteúdo do arquivo.

### Arquivos PDF (RF-002 e RF-003)

Todas as rotas exigem login; o arquivo de outro usuário responde `404`, como se não existisse.
Cada usuário tem uma cota de 500 MB em arquivos (`COTA_USUARIO_BYTES`).

| Endpoint | Descrição |
|---|---|
| `POST /arquivos?nome=<nome>.pdf` | Envia um PDF de até 50 MB **direto no corpo** (não em multipart). No Swagger, use o botão de escolher arquivo. Devolve `id`, `nome`, `tamanho_bytes` e `enviado_em`. |
| `GET /arquivos?deslocamento=0` | Lista até 10 PDFs do usuário, do mais recente ao mais antigo. Retorna `arquivos` com os mesmos metadados do upload, `total`, `usado_bytes` e `cota_bytes`. |
| `GET /arquivos/{id}` | Dados de um PDF. |
| `GET /arquivos/{id}/pdf` | Abre o PDF no navegador (ou baixa). |
| `DELETE /arquivos/{id}` | Exclui o PDF e libera espaço na cota. Retorna `204` sem corpo quando concluído, ou `202` se o PDF saiu da conta e ainda aguarda remoção do disco. A rotina de limpeza tenta novamente. |

O deslocamento padrão é zero. Para a segunda página, use `deslocamento=10`. O total de arquivos
e os bytes usados incluem todos os PDFs do usuário. O backend valida seleções múltiplas em
uma única consulta e retorna `404` se algum PDF estiver ausente ou pertencer a outro usuário.
Os resumos de documentos são independentes e continuam disponíveis quando o PDF é excluído.

Respostas de erro do envio:

| Código | Motivo |
|---|---|
| `401` | Sem login. Nada é gravado. |
| `413` | Arquivo acima de 50 MB, ou o envio ultrapassaria a cota de 500 MB do usuário. |
| `415` | O conteúdo não começa com `%PDF-` (renomear outro arquivo para `.pdf` não passa). |
| `507` | O disco do servidor ficaria abaixo da reserva de 500 MB livres (`RESERVA_DISCO_BYTES`). |

O PDF fica em `dados/pdfs/<id>.pdf`; o nome enviado serve só para exibição (recebe `.pdf` no fim
se não tiver). Envios interrompidos não deixam arquivo: o parcial é apagado na hora ou, se o
processo morrer no meio, na próxima inicialização.

Por que no corpo e não em multipart: com multipart (`UploadFile`), o FastAPI recebe o arquivo
inteiro antes de conferir o login. Com o PDF no corpo, a rota confere o login primeiro e depois
lê o envio em pedaços, gravando direto no disco e parando assim que passa de 50 MB.

### Resumos (RF-004 e RF-005)

Todas as rotas exigem login; o resumo ou o PDF de outro usuário responde `404`.

| Endpoint | Descrição |
|---|---|
| `POST /resumos/arquivo` | `{"arquivo_id": "<id do PDF>"}`. Extrai o texto do PDF, gera o resumo com o modelo e o guarda. Responde `201` com o resumo. Pode levar alguns segundos. |
| `POST /resumos/integrado` | `{"arquivo_ids": ["<id 1>", "<id 2>", ...]}`, de 2 a 10 PDFs sem repetição. Gera um único resumo consolidado, que indica de qual documento vem cada informação e aponta concordâncias e diferenças entre eles. Responde `201` com o resumo. |
| `GET /resumos?deslocamento=0` | Lista até 10 resumos do usuário, do mais recente ao mais antigo, com `resumos` e `total`. |
| `GET /resumos/{id}` | Um resumo. |
| `DELETE /resumos/{id}` | Exclui o resumo (`204`). O PDF de origem não é afetado. |

Cada resumo tem `id`, `conteudo` (Markdown), `entrada_truncada`, `criado_em` e `origens`, a lista
de PDFs de origem com `arquivo_id` e `nome`, na ordem da seleção (um item no resumo simples,
vários no integrado). O nome de cada PDF fica guardado no resumo: se um PDF for excluído, o
resumo continua disponível, com `arquivo_id` igual a `null` naquela origem.

Exemplo de resumo integrado:

```bash
curl -b cookies.txt -X POST https://13.58.162.232/resumos/integrado   -H "Content-Type: application/json"   -d '{"arquivo_ids": ["3f2c...", "9a41..."]}'
```

```json
{
  "id": "c0d1...",
  "conteudo": "Os dois relatórios tratam de ...",
  "entrada_truncada": false,
  "criado_em": "2026-12-05T13:20:00Z",
  "origens": [
    {"arquivo_id": "3f2c...", "nome": "vendas.pdf"},
    {"arquivo_id": "9a41...", "nome": "custos.pdf"}
  ]
}
```

O texto é extraído das primeiras 300 páginas, até 400 mil caracteres e por até 30 segundos
(`RESUMO_MAX_PAGINAS`, `RESUMO_MAX_CARACTERES` e `RESUMO_EXTRACAO_MAX_SEGUNDOS`). Se o documento
passar disso, só o início é resumido e `entrada_truncada` vem `true`. No resumo integrado, os
limites de caracteres e de tempo valem para a seleção inteira (até 10 PDFs, `RESUMO_MAX_ARQUIVOS`):
os PDFs são lidos um de cada vez, do menor para o maior, e cada um recebe uma parte igual do
tempo que sobrou, com um piso de 2 segundos para um PDF lento não fazer o seguinte falhar. Os
textos curtos entram inteiros e o restante do limite de caracteres é dividido igualmente entre
os longos, com o aviso de corte só no bloco do documento cortado. O resultado não depende da
ordem da seleção, que só define a numeração ("Documento 1", "Documento 2"...) usada pelo modelo
para citar a origem de cada informação, mesmo quando dois PDFs têm o mesmo nome. Assim, o tempo
de resposta e o custo da chamada ao modelo quase não crescem com o número de arquivos.

A extração roda fora do event loop, com no máximo duas ao mesmo tempo
(`EXTRACAO_PDF_SIMULTANEAS`). As demais esperam na fila por até 30 segundos
(`RESUMO_FILA_MAX_SEGUNDOS`) e, depois disso, recebem `503`. O tempo de extração só começa a
contar quando a requisição sai da fila. O PDF só fica travado enquanto é lido do disco:
durante a extração e a geração, ele pode ser excluído normalmente.

Respostas de erro da geração:

| Código | Motivo |
|---|---|
| `404` | PDF inexistente ou de outro usuário (no integrado, basta um da lista). |
| `422` | PDF sem texto extraível (por exemplo, digitalizado como imagem), corrompido ou protegido por senha; no integrado, a mensagem começa com o nome do PDF. Também para seleção inválida no integrado: vazia, com um só PDF, com mais de 10 ou com repetidos. |
| `502` | O modelo falhou ou devolveu uma resposta vazia. Nada é guardado. |
| `503` | A fila de extração ficou cheia por mais de `RESUMO_FILA_MAX_SEGUNDOS`. Nada é guardado; tente de novo. |
| `504` | O modelo não respondeu em `LLM_TIMEOUT_SEGUNDOS`. Nada é guardado. |

### Usando com `curl`

O `curl` precisa guardar o cookie entre as chamadas:

```bash
curl -b cookies.txt --data-binary @relatorio.pdf -H "Content-Type: application/pdf"   "https://13.58.162.232/arquivos?nome=relatorio.pdf"

curl -c cookies.txt -b cookies.txt -N -X POST https://13.58.162.232/conversa/mensagens \
  -H "Content-Type: application/json" -d '{"pergunta": "Olá!"}'

curl -c cookies.txt -b cookies.txt https://13.58.162.232/conversa
```

## 8. Problemas comuns

| Sintoma | Causa e solução |
|---|---|
| `failed to connect to the docker API` | O Docker Desktop está fechado. Abra-o e repita o comando. |
| `port is already allocated` ao subir o banco | Outro programa usa a porta 5434. Troque a porta em `infra/docker-compose.yml` e em `DATABASE_URL`. |
| `address already in use` ao iniciar a aplicação | Outro programa usa a porta 8001. Use outra: `uvicorn app.main:app --port 8002`. |
| PowerShell não deixa ativar o `.venv` | Rode uma vez: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| Com `curl` local, cada chamada cria uma conversa nova | O `curl` não guarda cookie `Secure` vindo de `http://`. Para testes locais com `curl`, use `COOKIE_SECURE=false` no `.env`. O navegador e o Swagger não têm esse problema. |
| A aplicação não inicia: `GEMINI_API_KEY não configurada` | Preencha a chave no `.env` (seção 4.1). |
| Toda pergunta recebe o evento `erro` | Chave inválida, sem internet ou limite de uso atingido (seção 4.2). O terminal da aplicação mostra o erro detalhado. |

## 9. Servidor (AWS EC2)

A instância é uma `t3.micro` com Ubuntu 26.04 (908 MB de RAM e 1 GB de swap). Tudo roda direto
nela, sem Docker:

| Componente | Detalhes |
|---|---|
| nginx | Portas 80 (redireciona para HTTPS) e 443, com certificado da Let's Encrypt. Repassa as requisições para a aplicação |
| Aplicação | `/home/ubuntu/CHATBOT-TCA`, branch `dev`, serviço `chatbot` do systemd em `127.0.0.1:8000`. Reinicia sozinha se cair e sobe junto com a instância |
| Banco | PostgreSQL 18, acessível só de dentro da instância |
| Configuração | `.env` na pasta da aplicação, com a senha do banco e a chave do Gemini |

O certificado do IP tem validade de seis dias. O timer `snap.certbot.renew.timer` executa a
renovação automática e o Certbot recarrega o nginx após renová-lo. Para verificar a renovação,
execute `sudo /snap/bin/certbot renew --dry-run --cert-name chatbot-ip --run-deploy-hooks --no-random-sleep-on-renew`.
A conta do Certbot foi criada sem e-mail; não há avisos por e-mail
se a renovação falhar. Se o IP público mudar, será necessário emitir outro certificado para ele.

### Acesso SSH

A porta 22 só aceita IPs liberados no *security group* da instância. Informe seu IP público
(https://checkip.amazonaws.com) a quem administra a conta da AWS e peça uma regra de entrada
**SSH, TCP 22, origem `<seu IP>/32`**. Se o SSH passar a expirar, confira se o seu IP mudou.

A chave `chatbot-key.pem` não é versionada: peça-a à equipe e guarde-a em `infra/`.

```bash
ssh -i infra/chatbot-key.pem ubuntu@13.58.162.232
```

### Publicar uma nova versão

Depois do merge na `dev`, dentro da instância:

```bash
cd ~/CHATBOT-TCA
git pull --ff-only origin dev
venv/bin/pip install -r requirements.txt   # só se requirements.txt mudou
sudo systemctl restart chatbot
```

Tabelas novas são criadas na inicialização, mas colunas novas em tabelas existentes não: se a
versão trouxer um `infra/migracao-*.sql`, rode-o antes de reiniciar, com
`sudo -u postgres psql -d chatbot -f infra/migracao-<nome>.sql`.

### Limites no nginx

O nginx barra abusos antes de a requisição chegar ao Python:

- **Tamanho do corpo:** o FastAPI lê um upload `multipart` inteiro, gravando-o em disco
  temporário, antes de conferir login e tamanho. Sem limite no nginx, alguém sem login poderia
  enviar gigabytes e encher o disco. O limite é definido por rota: baixo por padrão, maior só
  onde há upload. O padrão do próprio nginx (1 MB) recusaria imagens de perfil válidas entre
  1 e 2 MB.
- **Tentativas de login:** sem limite, uma senha pode ser testada à força bruta sem parar.

1. Crie `/etc/nginx/conf.d/limites.conf` (arquivos dessa pasta valem para todos os sites):

   ```nginx
   # Até 10 requisições por minuto por IP nas rotas de senha
   limit_req_zone $binary_remote_addr zone=login:10m rate=10r/m;

   # Até 10 envios de PDF por minuto por IP. Só o POST é limitado: a chave vazia dos outros
   # métodos não entra na conta, então listar e abrir arquivos (GET) não recebe 429.
   map $request_method $limite_upload {
       POST    $binary_remote_addr;
       default "";
   }
   limit_req_zone $limite_upload zone=upload:10m rate=10r/m;

   # Até 6 gerações de resumo por minuto por IP: cada uma é uma chamada paga ao modelo
   limit_req_zone $binary_remote_addr zone=resumo:10m rate=6r/m;
   limit_req_status 429;
   ```

2. No bloco `server` da porta 443 do site da aplicação, adicione:

   ```nginx
   client_max_body_size 1m;

   location = /usuarios/eu/imagem {
       client_max_body_size 3m;      # imagem de até 2 MB + folga do multipart
       proxy_pass http://127.0.0.1:8000;
   }

   location ~ ^/(auth/login|auth/registro|usuarios/eu/senha)$ {
       limit_req zone=login burst=10 nodelay;
       proxy_pass http://127.0.0.1:8000;
   }

   location = /arquivos {
       client_max_body_size 51m;     # PDF de até 50 MB + folga
       limit_req zone=upload burst=10 nodelay;
       proxy_request_buffering off;  # repassa o envio na hora: a aplicação confere o login
                                     # antes de o arquivo ser gravado
       proxy_http_version 1.1;       # com HTTP/1.0, o nginx ainda guardaria envios "chunked"
       proxy_pass http://127.0.0.1:8000;
   }

   location ~ ^/resumos/(arquivo|integrado)$ {
       limit_req zone=resumo burst=5 nodelay;
       proxy_read_timeout 240s;      # o padrão do nginx (60 s) cortaria a resposta antes
       proxy_pass http://127.0.0.1:8000;
   }
   ```

   Os 240 s cobrem o pior caso da geração de um resumo: até 30 s na fila, 30 s de extração mais
   2 s de piso para cada um dos outros 9 PDFs (48 s) e até 90 s do modelo, ou seja, 168 s, com
   folga para uma página lenta (o prazo de extração é conferido entre as páginas). Se o nginx
   cortasse antes, a aplicação ainda pagaria a chamada ao modelo e guardaria um resumo que o
   usuário não veria.

   As linhas `proxy_set_header` não são herdadas de outro `location`: copie para esses
   blocos as mesmas que existem no `location /`.

3. Teste a configuração e recarregue o nginx sem derrubar conexões:

   ```bash
   sudo nginx -t && sudo systemctl reload nginx
   ```

O `burst=10` tolera várias pessoas atrás do mesmo IP (como a rede da UFPI) entrando ao mesmo
tempo. Acima disso, o nginx responde `429`.

Sem `proxy_request_buffering off`, o nginx guardaria o PDF inteiro (até 51 MB) no próprio disco
antes de repassá-lo, inclusive de quem não está logado. Desligado (e com `proxy_http_version
1.1`), a aplicação recusa o envio sem login logo no início, e nada é gravado em disco.

### Permissões dos arquivos

Para os PDFs e imagens enviados não ficarem legíveis por outros usuários da instância, o
serviço cria arquivos só para o próprio dono:

```bash
sudo systemctl edit chatbot     # abre um arquivo de ajustes; acrescente as duas linhas abaixo
```

```ini
[Service]
UMask=0077
```

Depois, `sudo systemctl restart chatbot`. Arquivos já existentes não mudam; para ajustá-los:
`chmod -R go-rwx ~/CHATBOT-TCA/dados`.

### Logs

O erro 500 público mostra só `Internal Server Error`; a causa fica no log do serviço:

```bash
sudo journalctl -u chatbot -n 100 --no-pager   # últimas linhas
sudo journalctl -u chatbot -f                  # em tempo real
```

Para mudar uma configuração (seção 6), edite o `.env` e rode `sudo systemctl restart chatbot`.

> Use sempre o PostgreSQL. O primeiro deploy usou SQLite, e todo envio de pergunta falhava com
> HTTP 500: no SQLite, a chave `BIGINT` da tabela `mensagens` não é gerada automaticamente.
