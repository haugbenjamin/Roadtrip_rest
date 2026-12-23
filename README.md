# 🚗 Familien-Roadtrip

Streamlit-App: Start und Reiseziel eingeben und alle familienfreundlichen Pausen-Spots entlang der Route sehen, mit Entfernung, Fahrzeit, Umweg, Ausstattung und automatischem Pausenplan.

## Funktionen
- **Live-Daten** bei jeder Suche: OpenStreetMap (Overpass), Routing (OSRM), Adresssuche (Nominatim/Photon), Beschreibungen & Bilder (Wikipedia)
- **Alter der Kinder**: blendet Unpassendes aus (z. B. Wickeltische nur bis 3 Jahre, Minigolf ab 5, Kletterwald ab 6)
- **12 Kategorien**: Freizeitparks, Zoos, Bäder & Badeseen, Indoor-Spielplätze, Kletterwälder, Minigolf, Spielplätze, Restaurants mit Spielecke, Museen, Picknickplätze, Raststätten, WCs mit Wickeltisch
- **Für jeden Spot**: km ab Start, Fahrzeit, Uhrzeit bei Ankunft, Abstand zur Route, geschätzter Umweg, Öffnungszeiten, Eintritt, wetterfest, Wickeltisch, barrierefrei …
- **Pausenplan**: schlägt etwa alle X Minuten den besten Stopp vor (mit Alternativen), Ankunftszeit inkl. Pausen
- **Für Handy und Computer**: passt sich automatisch an die Bildschirmgröße an (auf dem Handy die Karte mit zwei Fingern bewegen)
- **Karte** mit Route, Pausen und allen Spots, **Filter/Sortierung**, **CSV-Export**, Navigation per Klick (Google Maps)

Kein API-Key nötig.

## Lokal starten
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Auf Streamlit Community Cloud hosten (kostenlos)
1. Diese Dateien in ein GitHub-Repository hochladen: `app.py`, `requirements.txt`, `.streamlit/config.toml`
2. Auf https://share.streamlit.io mit GitHub anmelden → **Create app**
3. Repository wählen, Main file: `app.py` → **Deploy**

## Hinweise
- Die öffentlichen Server (Overpass, OSRM) sind kostenlos, aber manchmal ausgelastet. Lange Strecken (über 800 km) brauchen 1–3 Minuten; Ergebnisse werden 6 Stunden zwischengespeichert.
- Fahrzeiten ohne Stau. Öffnungszeiten stammen aus OpenStreetMap, also vor Ort prüfen.
- Daten © OpenStreetMap-Mitwirkende (ODbL).
