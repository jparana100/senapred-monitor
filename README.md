# Monitor de Alertas Rojas Senapred → Telegram

Revisa https://senapred.cl/alertas cada 5 minutos y te avisa por Telegram cuando una Alerta Roja se declara, se amplía o modifica, se mantiene, se cancela o baja de nivel. Cada aviso trae los clientes sin luz que reporta la SEC en las comunas afectadas. Todos los días a las 07:52 llega un resumen con las Alertas Rojas vigentes.

## Configuración

- Secreto `CALLMEBOT_TG_USER` (Settings → Secrets and variables → Actions): tu usuario de Telegram, por ejemplo `@usuario`. Para varios destinatarios: `@uno|@dos` (cada uno debe enviar `/start` a @CallMeBot_txtbot).
- Settings → Actions → General → Workflow permissions: "Read and write permissions".
- Prueba: Actions → "Prueba Telegram" → Run workflow.
- Activación: Actions → "Monitor Alertas Rojas Senapred" → Run workflow. La primera corrida solo registra lo vigente y avisa "Monitor activado".

## Qué tienes que saber

- **Horario del resumen:** el cron va en UTC. `52 10 * * *` son las 07:52 en horario de verano de Chile. En abril, cámbialo a `52 11 * * *`.
- **Puntualidad:** el cron de GitHub puede atrasarse entre 5 y 20 minutos. Para disparo exacto, usar cron-job.org contra `https://api.github.com/repos/jparana100/senapred-monitor/actions/workflows/monitor.yml/dispatches` (POST, body `{"ref":"main"}`, token fine-grained con permiso Actions: Read and write).
- **Si Senapred cambia su página:** el workflow falla y GitHub manda un correo ("Run failed").
- **Varias actualizaciones seguidas:** si un evento cambia dos veces en menos de 5 minutos, llega solo la última.
- **Cruce con la SEC:** por nombre de comuna o región; las alertas provinciales quedan marcadas para revisión manual.

## Archivos

- `monitor.py`: lógica (modos `check`, `resumen`, `test`)
- `.github/workflows/monitor.yml`: cada 5 minutos
- `.github/workflows/resumen.yml`: resumen diario
- `.github/workflows/prueba.yml`: prueba manual
- `state/seen.json`: memoria de lo ya avisado (lo actualiza el bot)
