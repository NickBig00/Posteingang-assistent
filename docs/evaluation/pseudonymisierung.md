# Evaluation Pseudonymisierung (M18)

Testsatz: `samples/pseudonymization/cases.json` (25 synthetische Fälle). Erzeugt mit `python -m app.cli evaluate-pseudonymization`, ohne KI-Aufruf.

Gefunden heißt: Der Wert steht nicht mehr im Text, der an die KI ginge, und wurde als der erwartete Typ ersetzt. Fehlalarm heißt: ersetzt, obwohl kein personenbezogener Wert.

| Typ | erwartet | gefunden | Erkennungsrate | Fehlalarme |
| --- | ---: | ---: | ---: | ---: |
| NAME | 20 | 18 | 90,0% | 0 |
| EMAIL | 6 | 6 | 100,0% | 0 |
| TELEFON | 7 | 7 | 100,0% | 0 |
| IBAN | 2 | 2 | 100,0% | 0 |
| **gesamt** | 35 | 33 | **94,3%** | 0 |

Fälle, in denen mindestens ein Wert nicht ersetzt wurde: 2 von 25.

## Fälle mit Abweichung

- `p15_name_im_fliesstext`: nicht ersetzt: NAME
- `p22_unterschrift_unbekannt_ohne_gruss`: nicht ersetzt: NAME

## Einordnung

Die Pseudonymisierung ist die zweite Sicherung nach dem Gesundheits-Vorfilter (M17). Muster (E-Mail, Telefon, IBAN) erkennt sie per Regeln; Namen über die Mitgliederliste und eine lokale, regelbasierte Namenserkennung (Anrede, Vorstellung, Absender, Formularfeld, Grußformel). Namen ohne solchen Kontext im Fließtext erkennt sie nur, wenn sie in der Mitgliederliste stehen. Ein statistisches lokales Modell kann über das Interface `NameRecognizer` ergänzt werden (offene Frage in `docs/ENTSCHEIDUNGEN.md` 8.8).
