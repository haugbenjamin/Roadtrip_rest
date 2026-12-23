# Familien-Roadtrip (Streamlit-App)

Findet familienfreundliche Pausen-Spots entlang einer Autoroute. Live gehostet auf
Streamlit Community Cloud aus dem GitHub-Repo `haugbenjamin/Roadtrip_rest` (Branch `main`,
Datei `app.py`). Jeder Push auf `main` aktualisiert die Online-App automatisch.

## Wichtig
- Sprache der App und der Antworten: **Deutsch**. Der Nutzer ist kein Entwickler, also kurz
  und in einfachen Schritten erklären.
- GitHub: Commits und Pushes unter dem Konto **haugbenjamin**.
- Muss auf **Handy und Desktop** gut funktionieren (responsive CSS in `app.py`).
  Auf dem Handy keine Widgets, die die Tastatur öffnen (deshalb `st.pills` und
  `st.segmented_control` statt `multiselect` und `selectbox`). Eingaben werden nach dem
  Speichern gesperrt („✏️ Eingaben bearbeiten“), damit sie sich beim Scrollen nicht verstellen.

## Aufbau (`app.py`, eine Datei)
- Datenquellen, ohne API-Key: Nominatim/Photon (Geocoding), OSRM (Route),
  Overpass (OSM-Orte, parallel in Abschnitten von etwa 120 km, 6 h Cache), Wikipedia (Texte und Bilder).
- `CATEGORIES`: Overpass-Filter, Matcher, Farbe, Pausen-Priorität, passendes Kinderalter (`ages`).
- Kinderalter-Regler blendet unpassende Kategorien und Spots aus (OSM `min_age`/`max_age`).
- Spots werden auf die Route projiziert: km ab Start, Fahrzeit, Abstand, Umweg.
- Pausenplan: etwa alle X Minuten der beste Spot in der Nähe.
- Links: `place_link` öffnet die Google-Maps-Ortsseite (Bilder und Bewertungen), `nav_link` die Navigation.
- Karte: folium + streamlit-folium. Auf dem Handy wird die Karte mit zwei Fingern bewegt.

## Lokal starten
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```
