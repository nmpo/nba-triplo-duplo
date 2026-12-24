# Monitor de triplo-duplo (NBA)

Acompanha os jogos ao vivo (dados públicos da ESPN) e avisa no Telegram quando um jogador
atinge, em rebotes (R) e assistências (A):

| Quarto | R + A | Mínimo de cada |
|---|---|---|
| 1º | 5 | 2 |
| 2º | 10 | 4 |
| 3º | 14 | 6 |

Um alerta por jogador, por jogo e por quarto. O do 1º quarto chega sem som.

Depois do alerta, o jogador é acompanhado até o fim do jogo (4º quarto e prorrogação incluídos):
se o triplo-duplo sair, o bot responde ao alerta na hora ("✅ TRIPLO-DUPLO BATEU!"), no meio do jogo mesmo.
Ao fim do jogo há uma última conferência, para o TD que sai nos segundos finais. Os ids das mensagens
de alerta ficam em `mensagens.json` (para responder a elas).

- Secrets do repositório: `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
- Sem eles, `python monitor.py --uma-vez` apenas imprime os alertas.
