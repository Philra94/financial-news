# Financial News – aktueller Stand

**Stand vom 19. November 2026.** Financial News erstellt ein persönliches Morgenbriefing aus Primärmeldungen, YouTube-Transkripten und Kursdaten. Die Web-App im Rau-Consulting-Design bietet ein Videoarchiv, versionierte Ausgaben, eine Stimmungsrubrik und das Quellenprotokoll.

| Bereich | Aktueller Stand |
| --- | --- |
| Repository | [Philra94/financial-news auf GitHub](https://github.com/Philra94/financial-news), Standardbranch `main` |
| Web-App | [news.rauhome.net](https://news.rauhome.net/) im Heimnetz per HTTPS ohne App-Anmeldung |
| Deployment | Mac mini Echterdingen, Docker Compose unter `/opt/financial-news` mit `web` und `worker`. Traefik verwendet `compose.traefik.yml` und die Heimnetzregel `home-lan-only@file`. |
| Redaktion | Codex CLI mit ChatGPT-Anmeldung des Workers, `gpt-6.2-sol` auf Denkstufe `high` |
| Transkription | Der Worker lädt die öffentliche Audiospur und transkribiert sie lokal mit dem mehrsprachigen Whisper-Modell `base` auf der CPU mit `int8`. Modus `local_only`, Modellcache unter `data/cache/huggingface`. |

## Quellen und Ausgaben

- **Videoarchiv.** Die konfigurierten Kanäle sind Markus Koch Wall Street, Steve Eisman, New Money, Joseph Carlson und Joseph Carlson After Hours. Die App erfasst Videos über öffentliche YouTube-Kanalfeeds. Das Archiv zeigt den Transkriptstatus und hält erfolgreiche Transkriptversionen mit Zeitmarken fest. [Videoarchiv](https://news.rauhome.net/videos)
- **Primärquellen.** Federal Reserve und EZB sind die Standardfeeds. Weitere offizielle Feeds oder einzelne belegte Meldungen lassen sich über `config/primary-sources.json` einrichten. Die Redaktion stützt die Titelgeschichte auf passende Primärbelege und verlinkt die verwendeten Quellen. [Standardquellen](../config/primary-sources.default.json)
- **Kurse.** Trade Republic liefert öffentliche LS-Exchange-Kurse und Monatsverläufe für NVIDIA, Microsoft und SAP. Die Anwendung nutzt dazu ausschließlich Markt- und Instrumentendaten. Kurszeiten stehen direkt bei den Werten.
- **Stimmung und Fassungen.** Die Stimmungsrubrik führt belegte Einschätzungen nach Kanal und zum Markt auf und kennzeichnet fehlende Quellenabdeckung. Eine rechtzeitig veröffentlichte Morgenausgabe bleibt die Standardfassung. Spätere Fassungen erscheinen mit Veröffentlichungszeit als Nachträge.

## Betrieb auf Echterdingen

Der Benutzer-Cronjob startet täglich um **05:00 Uhr `Europe/Berlin`** das Skript `scripts/run-daily-pipeline.sh`. Der Laufmonitor prüft die Veröffentlichung bis zum Lieferfenster um 05:20 Uhr und dokumentiert verspätete, ausgebliebene oder reine Fallback-Ausgaben. Die Web-App zeigt den zuletzt überwachten Morgenlauf an. Bei mehreren langen Videos kann Whisper das Lieferfenster überschreiten.

Auf dem Mini lassen sich Container, Anmeldung des Workers und Laufprotokoll so prüfen:

```sh
cd /opt/financial-news
docker compose ps
docker compose exec -T worker codex login status
journalctl -t financial-news-daily
```

`data/news.sqlite3` enthält Videoarchiv, Jobs, Transkriptversionen und Briefings. Der Host hält `data/` und `config/` dauerhaft vor. Einstellungen aus der App liegen in `config/settings.runtime.json`, bei Bedarf hat `config/settings.local.json` Vorrang. Die Codex-Anmeldung liegt im separat eingebundenen privaten Verzeichnis des Workers.

## Prüfstand und offene Punkte

| Prüfung | Ergebnis |
| --- | --- |
| Web-App und API | Am 19. November per HTTPS ohne App-Anmeldung geprüft. Webcontainer und Worker liefen, der Cron-Dienst hatte den 05:00-Zeitplan geladen. |
| Redaktioneller Testlauf | GPT-6.2 Sol veröffentlichte am 19. November Version 1 mit einer Fed-Primärmeldung und drei Kursen samt Monatsverläufen. Die Ausgabe ist als teilweise abgedeckt gespeichert, weil im damals aktiven Untertitelmodus keine Transkripte verfügbar waren. [Testbriefing](https://news.rauhome.net/briefing/2026-11-19) |
| Lokales Whisper | Nach der Umstellung hat der produktive Worker einen regulären Videoauftrag abgeschlossen und ein englisches Transkript mit zwölf Segmenten im Archiv gespeichert. [Whisper-Testtranskript](https://news.rauhome.net/videos/h7fj23U3UBA) |
| Erster automatischer Lauf | Geplant für den 20. November um 05:00 Uhr. Beim Rücklesen am 19. November lag noch kein überwachter Morgenlauf vor. |
| Capital IQ | Die Anbindung für die lizenzierte API ist vorhanden. Auf dem Mini sind noch keine API-Zugangsdaten eingerichtet, daher steht der Live-Test aus. |
| Git-Stand | Der Mini wurde aus der lokalen Arbeitskopie deployt. Der Stand enthält uncommittete Änderungen auf Basis von `d08c8a2`. |
