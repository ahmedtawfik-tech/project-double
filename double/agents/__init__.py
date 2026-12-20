"""The six agents. Each is a separate module with one public entry point.

scout    - finds candidate setups from past data only
analyst  - turns a candidate into a structured proposal (or REJECT)
risk     - deterministic limits, absolute veto
execute  - accepts only an unchanged, valid approval; simulation only
learn    - reads the closed-trade journal; never changes settings
improve  - proposes one change and tests it; never deploys it
"""
