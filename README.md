# Vera bot
Run: `pip install -r requirements.txt` then `uvicorn bot:app --host 0.0.0.0 --port 8080`
Set env vars TEAM_NAME, MEMBER_NAME, CONTACT_EMAIL. Use one worker (state is in memory).
Approach: deterministic templates per trigger kind, only pushed facts; rules for auto-reply, opt-out, intent.
Tradeoff: less fluent than an LLM composer, but fast, free and cannot hallucinate research or offers.
