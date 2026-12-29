import time

from google import genai
from google.genai import types
from google.genai.errors import ServerError, ClientError

from app.core.config import settings


client = genai.Client(
    api_key=settings.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=45_000),  # 45 seconds (in ms)
)

MODEL = "gemini-3.8-flash"
FALLBACK_MODEL = "gemini-3.5-flash-lite"


def generate_ai_feedback(mcq_summary: str, remarks_summary: str) -> str:
    prompt = f"""
You are a senior school evaluator writing a crisp, analytical monthly performance brief for a teacher.
The full MCQ score table is already displayed separately in the report.

AUTHORITATIVE MCQ SCORES:
{mcq_summary}

WRITTEN OBSERVER REMARKS:
{remarks_summary}

Write a direct, insightful review in plain text (110 to 160 words total).

Structure it with EXACTLY these 4 short labels (no markdown, no **asterisks**, no numbering):

Key Finding:
Write 1-2 sharp sentences identifying the main pattern or gap in the scores (for example, strong planning vs. weak classroom execution) and explicitly connecting it to the observer's remarks.

Strengths:
Up to 2 short bullets starting with "- ". Mention only genuine high-performing areas (85%+) or positive remarks. Do not force praise where none exists.

Priority Gaps:
Up to 2 short bullets starting with "- ". Group related low scores instead of listing every item one by one, and tie them directly to the classroom issues noted in the remarks.

Next-Month Focus:
2-3 concrete, observable actions the teacher should apply before the next observation. Avoid vague advice like "improve engagement" — say specifically what to do in class.

STRICT RULES:
- Do NOT repeat the full list of MCQ questions or scores.
- Never recalculate, alter, round differently, or invent scores or facts.
- Cite a score only when it sharpens a specific point, and copy it exactly as provided.
- Be honest, constructive, and free of corporate filler.
- Return only the 4 sections, with no greeting, title, or preamble.
"""

    models_to_try = [MODEL, FALLBACK_MODEL]
    last_error = None

    for model in models_to_try:
        for attempt in range(2):
            start = time.time()
            try:
                print(
                    f"[AI Feedback] Calling model={model} (attempt {attempt + 1}/2)...",
                    flush=True,
                )
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                )

                if not response.text:
                    raise RuntimeError(f"Gemini ({model}) returned an empty response")

                elapsed = time.time() - start
                print(
                    f"[AI Feedback] Completed with model={model} in {elapsed:.1f}s",
                    flush=True,
                )
                return response.text.strip()

            except ServerError as e:
                last_error = e
                elapsed = time.time() - start
                print(
                    f"[AI Feedback] ServerError on model={model} after {elapsed:.1f}s: {e}",
                    flush=True,
                )
                if ("503" in str(e) or "UNAVAILABLE" in str(e)) and attempt == 0:
                    time.sleep(2)
                    continue
                break  # move to fallback model

            except ClientError as e:
                last_error = e
                elapsed = time.time() - start
                print(
                    f"[AI Feedback] ClientError on model={model} after {elapsed:.1f}s: {e}",
                    flush=True,
                )
                code = getattr(e, "code", None)
                if code in (404, 429):
                    break  # move to fallback model
                raise

            except Exception as e:
                last_error = e
                elapsed = time.time() - start
                print(
                    f"[AI Feedback] Error/timeout on model={model} after {elapsed:.1f}s: {e}",
                    flush=True,
                )
                break  # move to fallback model

    raise RuntimeError(f"Unable to generate AI feedback. Last error: {last_error}")


def generate_ai_feedback_with_retry(
    mcq_summary: str,
    remarks_summary: str,
    max_attempts: int = 1,
) -> str:
    last_error = None
    for attempt in range(max_attempts):
        try:
            feedback = generate_ai_feedback(mcq_summary, remarks_summary)
            if feedback:
                return feedback
        except Exception as e:
            last_error = e
            if attempt + 1 >= max_attempts:
                raise

    if last_error:
        raise last_error
    raise RuntimeError("Unable to generate AI feedback")
