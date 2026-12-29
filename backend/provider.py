import asyncio, os, time, math, random
import httpx
from django.db import connections
from controls import reserve, Fault, limit, log

MODEL = os.getenv("CHAT_MODEL", "gemini-3.5-flash-lite")
EMBED = "gemini-embedding-001"


async def db(fn, *args, **kwargs):
    def invoke():
        try:
            return fn(*args, **kwargs)
        finally:
            connections.close_all()

    return await asyncio.to_thread(invoke)


def price(embedding, inputs, outputs):
    rate = float(os.getenv("EMBED_PRICE" if embedding else "INPUT_PRICE", "0.15"))
    return (inputs * rate + outputs * float(os.getenv("OUTPUT_PRICE", "1.25"))) / 1e6


async def call(client, user, text, task=None, system="", output=None):
    from telemetry import span

    with span("embedding" if task else "generation"):
        return await dispatch(client, user, text, task, system, output)


async def dispatch(client, user, text, task=None, system="", output=None):
    model = EMBED if task else MODEL
    output = 0 if task else output or limit("OUTPUT_TOKENS", 768)
    content = {"parts": [{"text": text}]}
    if task:
        method = "embedContent"
        body = dict(
            model="models/" + model,
            content=content,
            taskType=task,
            outputDimensionality=768,
        )
    else:
        method = "generateContent"
        body = dict(
            systemInstruction={"parts": [{"text": system}]},
            contents=[content],
            generationConfig=dict(
                temperature=0,
                maxOutputTokens=output,
            ),
        )
    estimate = len((system + text).encode()) + 64
    if estimate + output > limit("CONTEXT_TOKENS", 24000):
        raise Fault(413, "Context too large. Reduce the question or top_k.")
    for attempt in range(2):
        usage = await db(
            reserve, user, model, estimate + output, price(task, estimate, output)
        )
        started = time.monotonic()
        usage.outcome = "failure"
        try:
            response = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:{method}",
                json=body,
                headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            )
            if response.status_code == 429:
                delay = response.headers.get("Retry-After", "60")
                try:
                    for detail in response.json()["error"]["details"]:
                        if "retryDelay" in detail:
                            delay = detail["retryDelay"].rstrip("s")
                except (ValueError, KeyError, TypeError):
                    pass
                try:
                    delay = max(1, math.ceil(float(delay)))
                except (ValueError, OverflowError):
                    delay = 60
                usage.outcome = "limited"
                raise Fault(
                    429,
                    f"Provider quota exceeded. Try again in {delay} seconds.",
                    delay,
                )
            response.raise_for_status()
            data = response.json()
            counts = data.get("usageMetadata", {})
            usage.tokens = counts.get("totalTokenCount", estimate + output)
            inputs = counts.get("promptTokenCount", estimate)
            usage.cost = price(task, inputs, max(0, usage.tokens - inputs))
            if task:
                result = data["embedding"]["values"]
                if len(result) != 768 or not all(map(math.isfinite, result)):
                    raise ValueError
            else:
                result = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            usage.outcome = "ok"
            return result
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            if (
                attempt
                or isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code < 500
            ):
                raise Fault(503, "Model unavailable. Retry shortly.", 30) from None
        finally:
            usage.ms = int((time.monotonic() - started) * 1000)
            await db(usage.save)
            log(
                "provider",
                model=model,
                outcome=usage.outcome,
                ms=usage.ms,
                tokens=usage.tokens,
            )
        await asyncio.sleep(random.uniform(0.2, 0.8))
