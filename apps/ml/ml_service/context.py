"""Count complete message bodies, leaving room for chat formatting and output."""
import gzip
import hashlib
import logging
from functools import lru_cache
from importlib.resources import files

from tokenizers import Tokenizer

from ml_service.config import DEFAULT_OLLAMA_MODEL, Settings
from ml_service.errors import EvaluationFailure

logger = logging.getLogger(__name__)


def _unbounded(tokenizer: Tokenizer) -> Tokenizer:
    # A tokenizer exported for training can silently stop counting at max_length.
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


@lru_cache(maxsize=1)
def _bundled_tokenizer() -> Tokenizer:
    asset = files("ml_service").joinpath("assets", "qwen3-4b-instruct-2507.tokenizer.json.gz")
    source = gzip.decompress(asset.read_bytes())
    if hashlib.sha256(source).hexdigest() != "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4":
        raise RuntimeError("Bundled Qwen tokenizer checksum mismatch")
    return _unbounded(Tokenizer.from_str(source.decode("utf-8")))


def load_tokenizer(settings: Settings) -> Tokenizer | None:
    if settings.tokenizer_path is not None:
        try:
            return _unbounded(Tokenizer.from_file(str(settings.tokenizer_path)))
        except Exception as exc:
            raise ValueError("Cannot load tokenizer from ML_TOKENIZER_PATH") from exc
    if settings.ollama_model == DEFAULT_OLLAMA_MODEL:
        return _bundled_tokenizer()
    logger.warning("No matching tokenizer. Using UTF-8 byte counts. Set ML_TOKENIZER_PATH for this model.")
    return None


def input_size(messages: list[dict[str, str]], tokenizer: Tokenizer | None) -> int:
    return sum(
        len(tokenizer.encode(message["content"], add_special_tokens=False))
        if tokenizer is not None else len(message["content"].encode("utf-8"))
        for message in messages
    )


def check_context(messages: list[dict[str, str]], settings: Settings, tokenizer: Tokenizer | None = None) -> None:
    used = input_size(messages, tokenizer)
    budget = settings.input_tokens
    logger.info("context_checked count=%d budget=%d unit=%s", used, budget, "tokens" if tokenizer else "bytes")
    if used > budget:
        raise EvaluationFailure(
            "CONTEXT_TOO_LARGE",
            "Материалы и работа превышают доступный объём контекста. Сократите документы или увеличьте ML_CONTEXT_TOKENS после проверки памяти.",
            status=413,
        )
