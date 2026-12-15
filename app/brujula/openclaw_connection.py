class ConnectionError(RuntimeError):pass
def profile(*args,**kwargs):return None
def invoke(*args,**kwargs):raise ConnectionError("Integración externa omitida")
text=speech=transcribe=invoke
