"""Real TSE payloads for brazil_client.py's own tests -- trimmed (top
candidates only) but otherwise verbatim from the actual live fetches made
against resultados.tse.jus.br on 2026-08-31 (2022's real first-round
national/São Paulo totals, election_code 544, and the real second-round
national total, election_code 545). Confirms the parser against genuine
TSE output rather than a hand-written guess at the shape.
"""

# https://resultados.tse.jus.br/oficial/ele2022/544/dados-simplificados/br/br-c0001-e000544-r.json
REAL_BR_ROUND1_2022 = {
    "ele": "544", "tpabr": "br", "cdabr": "br", "t": "1",
    "s": "472075", "st": "472075", "pst": "100,00",
    "c": "123682372", "pc": "79,05", "a": "32770982", "pa": "20,95",
    "cand": [
        {
            "seq": "1", "sqcand": "280001607829", "n": "13", "nm": "LULA",
            "cc": "PT - Federação Brasil da Esperança - FE BRASIL (PT/PC do B/PV) / SOLIDARIEDADE / Federação PSOL REDE (PSOL/REDE) / PSB / AGIR / AVANTE / PROS",
            "nv": "GERALDO ALCKMIN", "e": "s", "st": "2º turno", "dvt": "Válido",
            "vap": "57259504", "pvap": "48,43",
        },
        {
            "seq": "2", "sqcand": "280001618036", "n": "22", "nm": "JAIR BOLSONARO",
            "cc": "PL - PP / REPUBLICANOS / PL", "nv": "BRAGA NETTO", "e": "s",
            "st": "2º turno", "dvt": "Válido", "vap": "51072345", "pvap": "43,20",
        },
        {
            "seq": "3", "sqcand": "280001607833", "n": "15", "nm": "SIMONE TEBET",
            "cc": "MDB - MDB / Federação PSDB Cidadania (PSDB/CIDADANIA) / PODE",
            "nv": "MARA GABRILLI", "e": "n", "st": "Não eleito", "dvt": "Válido",
            "vap": "4915423", "pvap": "4,16",
        },
    ],
}

# https://resultados.tse.jus.br/oficial/ele2022/544/dados-simplificados/sp/sp-c0001-e000544-r.json
REAL_SP_ROUND1_2022 = {
    "ele": "544", "tpabr": "uf", "cdabr": "SP", "t": "1",
    "s": "101073", "st": "101073", "pst": "100,00",
    "c": "27189714", "pc": "78,39", "a": "7495213", "pa": "21,61",
    "cand": [
        {
            "seq": "1", "sqcand": "280001618036", "n": "22", "nm": "JAIR BOLSONARO",
            "cc": "PL - PP / REPUBLICANOS / PL", "nv": "BRAGA NETTO", "e": "s",
            "st": "2º turno", "dvt": "Válido", "vap": "12239989", "pvap": "47,71",
        },
        {
            "seq": "2", "sqcand": "280001607829", "n": "13", "nm": "LULA",
            "cc": "PT - Federação Brasil da Esperança - FE BRASIL (PT/PC do B/PV) / SOLIDARIEDADE / Federação PSOL REDE (PSOL/REDE) / PSB / AGIR / AVANTE / PROS",
            "nv": "GERALDO ALCKMIN", "e": "s", "st": "2º turno", "dvt": "Válido",
            "vap": "10490032", "pvap": "40,89",
        },
    ],
}

# https://resultados.tse.jus.br/oficial/ele2022/545/dados-simplificados/br/br-c0001-e000545-r.json
REAL_BR_ROUND2_2022 = {
    "ele": "545", "tpabr": "br", "cdabr": "br", "t": "2",
    "s": "472075", "st": "472075", "pst": "100,00",
    "c": "124252796", "pc": "79,41", "a": "32200558", "pa": "20,59",
    "cand": [
        {
            "seq": "1", "sqcand": "280001607829", "n": "13", "nm": "LULA",
            "cc": "PT - Federação Brasil da Esperança - FE BRASIL (PT/PC do B/PV) / SOLIDARIEDADE / Federação PSOL REDE (PSOL/REDE) / PSB / AGIR / AVANTE / PROS",
            "nv": "GERALDO ALCKMIN", "e": "s", "st": "Eleito", "dvt": "Válido",
            "vap": "60345999", "pvap": "50,90",
        },
        {
            "seq": "2", "sqcand": "280001618036", "n": "22", "nm": "JAIR BOLSONARO",
            "cc": "PL - PP / REPUBLICANOS / PL", "nv": "BRAGA NETTO", "e": "n",
            "st": "Não eleito", "dvt": "Válido", "vap": "58206354", "pvap": "49,10",
        },
    ],
}
