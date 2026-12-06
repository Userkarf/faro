# Faro

Lê os grupos de promoção do Telegram com a sua conta, monta um histórico de preços a partir do que o grupo já postou e avisa pelo bot quando aparece algo da sua lista de desejos a um preço bom ou um bug de preço. Cada produto ganha uma página com as ofertas por loja, o gráfico do histórico e uma análise de prós e contras feita pelo Claude com reviews da web.

## Como funciona

```
mensagem do grupo
  └─ Telethon (tempo real ou histórico)
      └─ Claude Haiku extrai: produto, marca, modelo, preço final, cupom, loja, tipo (normal, relâmpago, bug)
          └─ liga ao produto: id da loja no link (ASIN, MLB...) ou marca + modelo
              └─ compara com as ofertas anteriores do mesmo produto
                  └─ bateu um desejo ou é bug? alerta no bot, depois gera a análise
```

Um produto, várias ofertas: o mesmo monitor na Amazon, KaBuM! e Mercado Livre vira um produto só, com três ofertas.

## Primeira vez

Requer Python 3.11 ou mais novo.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # preencha seguindo os comentários
python -m faro login        # pede o código que chega no seu Telegram
python -m faro backfill -n 3000   # importa as 3000 mensagens mais recentes de cada grupo
python -m faro run          # coletor ao vivo + interface em http://127.0.0.1:8000
```

Quer ver a interface antes de configurar qualquer coisa? `python -m faro demo` cria um banco com dados inventados em `data/demo.db` e sobe a interface.

## Comandos

| Comando | O que faz |
|---|---|
| `python -m faro login` | Cria a sessão do Telegram em `data/faro.session` |
| `python -m faro backfill [-n N]` | Lê o histórico dos grupos. Sem `-n`, lê tudo, do mais antigo ao mais novo |
| `python -m faro reprocess [-n N]` | Relê as mensagens já guardadas com o extrator atual. Apaga as ofertas delas e extrai de novo, sem alertar. Serve para quando você troca de modelo ou melhora o prompt |
| `python -m faro run` | Escuta mensagens novas e serve a interface, num processo só |
| `python -m faro serve` | Só a interface |
| `python -m faro demo` | Interface com dados de exemplo |
| `python -m pytest` | Testes |

## Custos

A extração só chama o Claude para mensagens que têm preço, e usa o Haiku. A análise usa o Sonnet com busca na web (até 5 buscas por produto) e só roda quando um alerta sai ou quando você clica em "Analisar produto". O backfill completo de um grupo grande é a parte que mais gasta: comece com `-n` pequeno e acompanhe o uso no console da Anthropic.

Sem `ANTHROPIC_API_KEY` tudo funciona com um parser de regex, que acerta mensagens no formato padrão e erra bastante em bugs e relâmpagos.

## No homelab

O arquivo `deploy/faro.service` deixa o Faro rodando como serviço do systemd. A interface não tem login: mantenha `FARO_HOST=127.0.0.1` ou exponha só pela Tailscale, nunca direto na internet. Com a Tailscale, coloque o endereço em `FARO_PUBLIC_URL` e o alerta ganha um botão para abrir o histórico no celular.

## Para o seu amigo

Cada pessoa roda a própria cópia, com o próprio `.env`. A sessão em `data/faro.session` dá acesso total à sua conta do Telegram: não envie a pasta `data/` nem o `.env` para ninguém.

## Pix

Gerar o Pix sozinho exigiria automatizar o checkout de cada loja (login, carrinho, frete), o que quebra a cada mudança no site e costuma violar os termos de uso. O alerta leva direto à página do produto, com o cupom pronto para copiar.

## Arquivos

```
faro/
  config.py     variáveis do .env
  db.py         schema SQLite
  links.py      expande encurtadores e extrai o id do produto na loja
  extract.py    mensagem → ofertas (Claude ou regex)
  pricing.py    veredito do preço contra o histórico
  pipeline.py   salva, liga ao produto, decide se alerta
  analyze.py    análise com busca na web
  notify.py     mensagem do bot
  collector.py  Telethon: tempo real e histórico
  api.py        API e interface
web/            interface (HTML, CSS e JS puros)
```
