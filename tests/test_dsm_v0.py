from dsm_v0.dsm_client import DSMClient
from dsm_v0.replay import replay_session

dsm = DSMClient()

dsm.start_session()

dsm.log_event("user_input", {"text": "hello"})
dsm.log_event("llm_response", {"text": "hi there"})
dsm.log_event("tool_call", {"cmd": "ls -la"})

dsm.end_session()

replay_session(dsm.session_id)
