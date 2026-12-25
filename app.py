import csv
from datetime import datetime, timezone
import json
import os
import random

import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
import streamlit as st

SCORE_FILE = "score_history.json"
CACHE_FILE = "azf_erklaerungen.json"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

st.set_page_config(page_title="AZF Fragentrainer", page_icon="✈️")


# 1. Fragen aus der CSV-Datei laden
@st.cache_data
def load_questions():
  questions = []
  try:
    with open("fragen.csv", mode="r", encoding="utf-8") as f:
      reader = csv.DictReader(f, delimiter=";")
      for row in reader:
        options = [
            row["Antwort_A"],
            row["Antwort_B"],
            row["Antwort_C"],
            row["Antwort_D"],
        ]
        questions.append({"question": row["Frage"], "options": options})
  except FileNotFoundError:
    st.error(
        "Die Datei 'fragen.csv' wurde nicht gefunden. Bitte platziere sie im"
        " gleichen Ordner wie die app.py."
    )
  return questions


# 2. Lokalen JSON-Cache laden (Blitzschnell, ohne API & ohne PDF)
@st.cache_data
def load_cache():
  if os.path.exists(CACHE_FILE):
    try:
      with open(CACHE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
        if isinstance(data, list):
          return {item["question"]: item["explanation"] for item in data}
        elif isinstance(data, dict):
          return data
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
      st.error(f"Fehler beim Laden des Caches: {e}")
      return {}
  return {}


# 3. Google-Sheets-Leaderboard & Fallback-Historie
def has_sheets_config() -> bool:
  return "gcp_service_account" in st.secrets and "leaderboard" in st.secrets


@st.cache_resource
def get_worksheet():
  creds = Credentials.from_service_account_info(
      dict(st.secrets["gcp_service_account"]), scopes=SCOPES
  )
  client = gspread.authorize(creds)
  cfg = st.secrets["leaderboard"]
  sheet = client.open_by_key(cfg["spreadsheet_id"])
  return sheet.worksheet(cfg.get("worksheet_name", "scores"))


def load_local_scores():
  if os.path.exists(SCORE_FILE):
    try:
      with open(SCORE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)
    except (OSError, json.JSONDecodeError):
      return []
  return []


def save_local_score(player, score, total):
  history = load_local_scores()
  history.append({
      "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
      "player": player,
      "score": score,
      "total": total,
      "percentage": round((score / total) * 100, 1) if total else 0.0,
  })
  try:
    with open(SCORE_FILE, "w", encoding="utf-8") as f:
      json.dump(history, f, indent=4)
  except OSError:
    pass


def save_score(score, total):
  player = (st.session_state.get("player_name") or "Gast").strip() or "Gast"
  pct = round((score / total) * 100, 1) if total else 0.0
  timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

  st.session_state.setdefault("session_scores", []).append({
      "timestamp": timestamp,
      "player": player,
      "score": int(score),
      "total": int(total),
      "percentage": pct,
  })

  if not has_sheets_config():
    save_local_score(player, score, total)
    return False, "Keine Google-Secrets gefunden – lokal/in Session gespeichert."

  try:
    ws = get_worksheet()
    ws.append_row(
        [timestamp, player, int(score), int(total), pct],
        value_input_option="USER_ENTERED",
    )
    load_leaderboard.clear()
    return True, "Ergebnis im gemeinsamen Leaderboard gespeichert."
  except Exception as exc:
    save_local_score(player, score, total)
    return False, f"Sheets-Fehler (lokal gesichert): {exc}"


@st.cache_data(ttl=15)
def load_leaderboard() -> pd.DataFrame:
  cols = ["timestamp", "player", "score", "total", "percentage"]
  if not has_sheets_config():
    fallback = st.session_state.get("session_scores") or load_local_scores()
    return pd.DataFrame(fallback, columns=cols) if fallback else pd.DataFrame(columns=cols)

  try:
    rows = get_worksheet().get_all_records()
  except Exception:
    fallback = st.session_state.get("session_scores") or load_local_scores()
    return pd.DataFrame(fallback, columns=cols) if fallback else pd.DataFrame(columns=cols)

  if not rows:
    return pd.DataFrame(columns=cols)

  df = pd.DataFrame(rows)
  for col in cols:
    if col not in df.columns:
      df[col] = None
  return df.sort_values(
      by=["percentage", "score", "timestamp"],
      ascending=[False, False, False],
      na_position="last",
  )


all_questions = load_questions()
ai_cache = load_cache()

# --- SIDEBAR FÜR EINSTELLUNGEN ---
with st.sidebar:
  st.header("⚙️ Einstellungen")
  st.text_input("Name fürs Leaderboard", key="player_name", value="Gast")
  if ai_cache:
    st.success(f"✅ Lokaler Cache geladen ({len(ai_cache)} Erklärungen)")
  else:
    st.warning(
        f"⚠️ Keine '{CACHE_FILE}' gefunden! Bitte platziere die JSON-Datei im"
        " Ordner."
    )

  st.markdown("---")
  st.markdown("### Über den Trainer")
  st.markdown(
      "Offizieller Fragenkatalog AZF (Bundesnetzagentur).\n*Turbo-Modus:* 0"
      " API-Abfragen im laufenden Betrieb!"
  )

st.title("✈️ AZF Fragentrainer – Turbo-Modus")

if not all_questions:
  st.stop()

# Session State Initialisierung
if "session_active" not in st.session_state:
  st.session_state.session_active = False

# --- HAUPTMENÜ / STARTBILDSCHIRM ---
if not st.session_state.session_active:
  st.subheader("Bereit für eine neue Trainings-Session?")
  st.write(
      "Eine Session besteht aus **40 zufälligen Fragen** aus dem gesamten"
      " Katalog."
  )

  # SCHALTER VOR DER SESSION: KI-Erklärungen ein-/ausschalten
  use_ai_toggle = st.checkbox(
      "🧠 Ausführliche Fluglehrer-Erklärungen für diese Session aktivieren",
      value=True,
      help=(
          "Wenn aktiv, werden zu den beantworteten Fragen sofort die"
          " ausführlichen Erklärungen aus der lokalen JSON-Datei angezeigt."
      ),
  )

  # Gemeinsames Leaderboard anzeigen
  lb_df = load_leaderboard()
  if not lb_df.empty:
    st.markdown("### 🏆 Gemeinsames Scoreboard")
    total_sessions = len(lb_df)
    avg_score = round(pd.to_numeric(lb_df["percentage"], errors="coerce").mean(), 1)
    col1, col2 = st.columns(2)
    col1.metric("Absolvierte Sessions", total_sessions)
    col2.metric("Durchschnittliche Quote", f"{avg_score} %")

    with st.expander("Leaderboard (Top 20) anzeigen"):
      st.dataframe(lb_df.head(20), use_container_width=True, hide_index=True)

  if st.button("🚀 Neue Session starten"):
    st.session_state.session_active = True
    st.session_state.qi = 0
    st.session_state.score = 0
    st.session_state.answered = False
    st.session_state.score_saved = False
    st.session_state.use_ai_session = use_ai_toggle

    num_questions = min(40, len(all_questions))
    st.session_state.current_session_questions = random.sample(
        all_questions, num_questions
    )

    first_q = st.session_state.current_session_questions[0]
    shuffled = list(enumerate(first_q["options"]))
    random.shuffle(shuffled)
    st.session_state.shuffled_options = shuffled
    st.rerun()

# --- LAUFENDE SESSION ---
else:
  session_questions = st.session_state.current_session_questions
  total_q = len(session_questions)

  if st.session_state.qi < total_q:
    q_data = session_questions[st.session_state.qi]

    st.progress((st.session_state.qi) / total_q)
    st.write(
        f"**Frage {st.session_state.qi + 1} von {total_q}** (Score:"
        f" {st.session_state.score})"
    )
    st.write(q_data["question"])

    options_text = [opt[1] for opt in st.session_state.shuffled_options]
    original_indices = [opt[0] for opt in st.session_state.shuffled_options]

    # Antwort-Auswahl
    if not st.session_state.answered:
      selected_option = st.radio(
          "Wähle deine Antwort:", options_text, key=f"q_{st.session_state.qi}"
      )

      if st.button("Antwort einreichen"):
        st.session_state.answered = True
        st.session_state.selected_option = selected_option
        selected_idx = options_text.index(selected_option)
        original_idx = original_indices[selected_idx]

        if original_idx == 0:
          st.success("Richtig! 🎉")
          st.session_state.score += 1
        else:
          st.error("Falsch!")
        st.rerun()

    else:
      # Feedback anzeigen nach Einreichen
      selected_idx = options_text.index(st.session_state.selected_option)

      for i, opt in enumerate(options_text):
        orig_idx = original_indices[i]
        is_correct_answer = orig_idx == 0
        is_user_choice = i == selected_idx

        if is_correct_answer:
          st.markdown(f"✅ **[Richtiges Ergebnis]** {opt}")
        elif is_user_choice and not is_correct_answer:
          st.markdown(f"❌ **[Deine Wahl (Falsch)]** {opt}")
        else:
          st.markdown(f"⚪ {opt}")

      st.write("")

      # --- ERKLÄRUNG BLITZSCHNELL AUS DER JSON LADEN (Falls Schalter AN war) ---
      st.markdown("---")
      if st.session_state.get("use_ai_session"):
        explanation = ai_cache.get(q_data["question"])
        if explanation:
          st.info(
              f"🧠 **Ausführliche Fluglehrer-Erklärung:**\n\n{explanation}"
          )
        else:
          st.info(
              "💡 Keine spezifische Erklärung für diese Frage in der JSON"
              " gefunden."
          )
      else:
        st.info("💡 KI-Erklärungen für diese Session deaktiviert.")

      st.markdown("---")
      if st.button("Nächste Frage"):
        st.session_state.qi += 1
        st.session_state.answered = False
        if st.session_state.qi < total_q:
          next_q = session_questions[st.session_state.qi]
          shuffled = list(enumerate(next_q["options"]))
          random.shuffle(shuffled)
          st.session_state.shuffled_options = shuffled
        st.rerun()

  else:
    # Session beendet -> Auswertung & Speichern
    final_score = st.session_state.score
    final_total = total_q
    percentage = round((final_score / final_total) * 100, 1)

    if not st.session_state.get("score_saved", False):
      ok, msg = save_score(final_score, final_total)
      st.session_state.score_saved = True
      st.session_state.save_status = (ok, msg)

    ok, msg = st.session_state.get("save_status", (False, ""))
    if ok:
      st.toast(msg)
    elif msg:
      st.info(msg)

    st.balloons()
    st.subheader("🏁 Session beendet!")
    st.write(
        f"Du hast **{final_score} von {final_total} Fragen** richtig"
        f" beantwortet."
    )
    st.metric("Erfolgsquote", f"{percentage} %")

    if percentage >= 85:
      st.success("Hervorragende Leistung! Das Prüfungswissen sitzt.")
    elif percentage >= 70:
      st.info("Gutes Ergebnis, aber da geht noch mehr!")
    else:
      st.warning("Da solltest du noch ein bisschen üben.")

    if st.button("Zurück zum Hauptmenü"):
      st.session_state.session_active = False
      st.session_state.score_saved = False
      st.rerun()
