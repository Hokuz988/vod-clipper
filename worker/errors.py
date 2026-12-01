class WorkerError(Exception):
    """Erro esperado do pipeline (mensagem amigável, sem traceback)."""


class VodUnavailable(WorkerError):
    """VOD expirado, privado, só para inscritos ou inexistente. Não adianta tentar de novo."""


class DiskFull(WorkerError):
    """Espaço em disco insuficiente."""


class ToolMissing(WorkerError):
    """Ferramenta externa não encontrada (ffmpeg, TwitchDownloaderCLI...)."""
