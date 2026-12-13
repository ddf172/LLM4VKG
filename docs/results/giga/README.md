# Sprawdzamy, czy tani model decyzyjny (Jev) może zastąpić LLM w matcherze LLM4VKG.

# Test giga: pełny pipeline matcherów na parach qpair

Porównaliśmy dwa backendy matchera na **46 parach** wyprowadzonych automatycznie z [.qpair](../../../datasets/rodi/cmt_structured/queries/) (SQL + SPARQL) zbiorów CMT i SIGKDD. Pierwszy backend to **LLM** (`deepseek-ovh-main` przez LiteLLM), drugi to **[Jev](https://docs.typesafe.ai/)** (`jev-1.14.0`, typowany model decyzyjny TypeSafe System One). Obie armie dostały **te same listy do 50 kandydatów BGE-M3**, zamrożone we [wsadach eksperymentu ddf172](../../../experiments/ddf172/inputs/) — retriever nie był badany, tylko odziedziczony.

Uruchomienie (wywołania na żywo, wymaga `TYPESAFE_API_KEY` i dostępnego LiteLLM):

```sh
python3 scripts/giga_test.py --arms llm,jev --topk 50
```

W przeciwieństwie do [eksperymentów ddf172](../../../experiments/ddf172/results/README.md), które odtwarzały zapisane odpowiedzi GPT, ten test dzwoni do obu modeli na żywo — **wyniki są niedeterministyczne i każdy run może przesunąć trafienie o parę**.

## Reguły punktacji

Złoty standard każdej pary pochodzi z jej SPARQL-a: dla zapytań o klasy ([`class`](../../../scripts/giga_test.py#L104)) to obiekt `rdf:type` (np. `:Author` → `Author`), dla zapytań o atrybuty to predykat właściwości (np. `:name` → `name`). Źródło dla matchera to tabela lub kolumna z SQL-a, rozszerzona o kolumnę rozróżniającą z klauzuli WHERE — dzięki temu `Person` z `is_Author` i `Person` z `is_Reviewer` to dwa osobne źródła ([`derive_pairs`](../../../scripts/giga_test.py#L183)).

**Model dostaje 1 punkt, gdy wskaże dokładnie złotą nazwę, i 0 punktów w każdym innym przypadku** — [porównanie bez uwzględniania wielkości liter](../../../scripts/giga_test.py#L481-L482). (W [teście ddf172](../../../experiments/ddf172/results/README.md) porównanie było z uwzględnieniem wielkości liter, więc wyniki obu testów nie są wprost porównywalne.)

Jeśli złej odpowiedzi nie było wśród 50 kandydatów, para jest **niepokryta** — matcher nie miał jak jej udzielić, i oba ramiona tracą ją z tego samego powodu.

## 1. Pokrycie kandydatów — sufit retrievera

**43/46 par (93,5%) miało złotą odpowiedź wśród kandydatów.** Trzy nie pokryły się, i to te same trzy, które retriever pominął w teście ddf172:

| Zapytanie | Źródło | Gold | Co odpowiedział LLM | Co odpowiedział Jev |
| --- | --- | --- | --- | --- |
| [CMT Q28](../../../datasets/rodi/cmt_structured/queries/Q28.qpair) | `ProgramCommittee.label` | `label` | `name` | `name` |
| [CMT Q38](../../../datasets/rodi/cmt_structured/queries/Q38.qpair) | `Review.comment` | `comment` | `review` | `review` |
| [SIGKDD Q28](../../../datasets/rodi/sigkdd_renamed/queries/Q28.qpair) | `program_committees.label` | `label` | `Name` | odrzucił parę |

Gold `label` i `comment` to adnotacje `rdfs:label` / `rdfs:comment`, których BGE-M3 nie umieszcza na listach kandydatów. [W sekcji 2 eksperymentu ddf172](../../../experiments/ddf172/results/README.md#2-rozszerzenie-listy-o-rdfslabel-i-rdfscomment) pokazano, że dopisanie obu adnotacji do list podnosi wynik z 140/143 do 143/143 — tu te same trzy pary odpadają na tym samym etapie.

**12 par zostało wykluczonych przed testem**: 10 z kategorii `link/path-*`, gdzie nazwy kolumn FK nie odpowiadają nazwom predykatów SPARQL (np. `Review.writtenBy` vs `:writeReview`), i 2 (`Paper.TYPE` = 1 vs 2) o konflikujących złotych odpowiedziach — jedna kolumna rozróżnia dwie różne klasy, a jej nazwa nie niesie tej informacji.

### Wnioski

**Wąskim gardłem jest retriever, nie matcher.** Trzy pary straciły szansę, zanim matcher zaczął pracować, i oba ramiona wypadły na nich tak samo. Rozwiązanie jest znane: rozszerzenie list kandydatów o adnotacje RDFS.

## 2. Skuteczność: LLM vs Jev

**LLM — 43/46; na pokrytych 43/43.** GPT poprawnie rozwiązał każdą parę, dla której poprawna odpowiedź w ogóle była dostępna.

**Jev — 42/46; na pokrytych 42/43 (97,7%).** Jedyna przegrana na pokrytej parze:

- **[CMT Q03](../../../datasets/rodi/cmt_structured/queries/Q03.qpair)** — źródło `Person.is_Co-author`, złota klasa `Co-author`. Jev [odpowiedział właściwością `hasCo-author` z etykietą „highly matching"](pairs.csv#L4). Nazwa kolumny sugeruje właściwość, więc Jev wybrał właściwość zamiast klasy.

| Backend | Trafienia | Wszystkie pary | Tylko pokryte | p50 | p95 | Śr. |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **LLM** (`deepseek-ovh-main`) | **43/46** | 93,5% | **43/43** | 1,04 s | 7,24 s | 2,17 s |
| **Jev** (`jev-1.14.0`) | 42/46 | 91,3% | 42/43 | **0,33 s** | **0,39 s** | **0,33 s** |

**Zgodność odpowiedzi obu ramion: 44/46 (95,7%).** Trzy niepokryte pary tracą oba ramiona (sekcja 1) plus Q03, gdzie Jev pomylił klasę z właściwością, a LLM nie.

Wydajność per kategoria: **klasy 25/25 (LLM) vs 24/25 (Jev), atrybuty 18/21 vs 18/21** — na atrybutach oba ramiona są identyczne, jedyna różnica to Q03.

### Wnioski

**Jev osiąga 97,7% skuteczności na parach z pokryciem przy medianie 3× krótszej i p95 ~18× krótszym od LLM.** Jedna strata to systematyczny, identyfikowalny błąd (klasa vs właściwość), a nie szum.

Koszt Jeva: ~25–45 tys. tokenów na run, czyli **~$0.001–0.002** przy cenie $0.042/MTOK z [raportu issue #13](../../../docs/results/issue13-jev-report.md). Uwaga: run publikowany wyprzedził [poprawkę liczenia tokenów](../../../scripts/giga_test.py#L532-L534) (TypeSafe zwraca `input_tokens`/`output_tokens`, nie `total_tokens`), więc liczba tokenów jest szacunkiem, nie pomiarem. LLM zużył 45 182 tokeny na ten sam test.

## Ograniczenia testu

- **46 par, jedno wykonanie, brak powtórzeń.** Różnica 1 pary między ramionami to w granicach zmienności obu modeli — tego samego zastrzeżenia o single-run użył [ddf172 w sekcji 5](../../../experiments/ddf172/results/README.md#5-statystyki-po-ukryciu-nazw-kolumn).
- **Gold nie zawsze istnieje w ontologii** (`label` w Q28) — część qpair wskazuje odpowiedzi spoza celów matchingu, co jest wadą qpair, nie matcherów.
- **Brak PostgreSQL i pełnego pipeline'u.** Test obejmuje tylko matcher na zamrożonych kandydatach; skalowanie na duże tabele i skomplikowane FK pozostaje niezbadane.
- **Jev jest typowany** — odpowiada wyłącznie wyborem z listy, więc nie wymyśli dopasowania spoza kandydatów i nie wyjaśni swojej decyzji słowami. To twardy limit możliwości, nie bug.

## Wniosek ogólny

**Na tym teście Jev jest wystarczająco dokładny (97,7% vs 100% na pokrytych parach), trzy razy szybszy i ~20× tańszy od LLM, a jedyna przegrana jest systematyczna i naprawialna** — dodanie adnotacji RDFS do list kandydatów usunęłoby jednocześnie 3 niepokryte pary sekcji 1.

**Ale 46 par to za mało, żeby wymienić backend w produkcji.** Przed decyzją potrzebny jest test na pełnym wzorcu 143 par (jak [reference.csv ddf172](../../../experiments/ddf172/reference.csv)) oraz powtórzenia, żeby oddzielić różnice systematyczne od zmienności modeli. Bez tego LLM zostaje backendem domyślnym; Jev nadaje się do scenariuszy, gdzie latencja i koszt ważą więcej niż różnica jednej pary.

---

[Każda para z odpowiedziami obu ramion](pairs.csv) · [Podsumowanie automatyczne](summary.md) · [Skrypt testowy](../../../scripts/giga_test.py) · [Eksperyment bazowy ddf172](../../../experiments/ddf172/results/README.md)