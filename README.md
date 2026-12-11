# Monitor de triplo-duplo (NBA)

Acompanha os jogos ao vivo (dados públicos da ESPN) e avisa no Telegram quando um jogador
atinge, em rebotes (R) e assistências (A):

| Quarto | R + A | Mínimo de cada |
|---|---|---|
| 1º | 5 | 2 |
| 2º | 10 | 4 |
| 3º | 14 | 6 |

Um alerta por jogador, por jogo e por quarto. O do 1º quarto chega sem som.

- Secrets do repositório: `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
- Sem eles, `python monitor.py --uma-vez` apenas imprime os alertas.
