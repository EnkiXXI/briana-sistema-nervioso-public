"""Operator-selected text models, independent of voice and body controls (26920)."""
PROFILES={
    'gemini_flash_low':('Google Gemini · 3.8 Flash · low','Gemini','gemini-3.8-flash','low'),
    'grok_47_low':('xAI · Grok 4.7 · low · prueba','Grok','grok-4.7','low'),
    'grok_47_high':('xAI · Grok 4.7 · high · prueba','Grok','grok-4.7','high'),
    'codex_sol_low':('Codex · GPT-6.1 Sol · low · experimental','Codex','gpt-6.1-sol','low'),
    'codex_sol_high':('Codex · GPT-6.1 Sol · high · experimental','Codex','gpt-6.1-sol','high'),
    'codex_astra_low':('Codex · GPT-6 Astra · low · experimental','Codex','gpt-6-astra','low'),
    'codex_astra_high':('Codex · GPT-6 Astra · high · experimental','Codex','gpt-6-astra','high'),
}
DEFAULT='gemini_flash_low'
