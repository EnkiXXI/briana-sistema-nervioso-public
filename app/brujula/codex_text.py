MODELS=()
EFFORTS=('low',)
class CodexError(RuntimeError):pass
def complete(*args,**kwargs):raise CodexError("Use the separate MCP bridge")
open_stream=complete
