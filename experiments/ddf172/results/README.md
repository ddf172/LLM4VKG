# Dopasowanie tabel i kolumn do ontologii

Dla 40 tabel i 103 kolumn porównaliśmy wybór modelu ze [wzorcem](../reference.csv). W CMT i SIGKDD każda para zapytań RODI wskazuje tę samą informację w bazie (SQL) i w ontologii (SPARQL). [Ontologia Chinook](../../../datasets/chinook/ontology.ttl) powstała ze schematu tej samej bazy, a dopasowania dla [Northwind](../../../datasets/northwind/ontology.ttl) dobraliśmy ręcznie.

## 1. Oryginalne nazwy tabel i kolumn

[**BGE-M3**](https://huggingface.co/BAAI/bge-m3) to model wyszukujący pojęcia o podobnym znaczeniu (*retriever*). Na podstawie schematu bazy z JSON-a [proponuje do 50 klas lub relacji dla tabeli i do 50 właściwości dla kolumny](../prepare_matcher.py#L87-L105). **GPT-6 Luna** (*matcher*) wybiera z listy jedno pojęcie albo wskazuje brak dopasowania.

**Baseline LLM4VKG** to nasze odtworzenie metody autorów z BGE-M3 i [ich instrukcją dla matchera](../../../scripts/run_components.py#L151). **GPT uzyskał 140/143, bo dla trzech kolumn retriever nie przekazał mu poprawnej właściwości z ontologii.** We wszystkich pozostałych przypadkach GPT wybrał poprawnie.

W SIGKDD dla kolumny `papers.title` BGE-M3 umieścił na pierwszym miejscu `Name_of_sponsor`. GPT poprawnie wybrał drugą z 18 propozycji, czyli `hasTitle`. Wybieranie zawsze pierwszej propozycji BGE-M3 dało 133 trafienia.

| Wariant | CMT | SIGKDD | Chinook | Northwind | Razem |
| --- | ---: | ---: | ---: | ---: | ---: |
| [**Baseline LLM4VKG** — BGE-M3 i GPT](baseline/) | 12/14 | 22/23 | 64/64 | 42/42 | **140/143** |
| Pierwsza propozycja BGE-M3 | 11/14 | 20/23 | 62/64 | 40/42 | 133/143 |
| [GPT ze schematem bazy i opisem ontologii](context/) | 12/14 | 22/23 | 64/64 | 42/42 | 140/143 |
| [GPT ze statystykami kolumn](profiles/) | 12/14 | 22/23 | 64/64 | 42/42 | 140/143 |
| [GPT w odwrotnym kierunku](reverse/) | 10/14 | 22/23 | 64/64 | 42/42 | 138/143 |
| [GPT po dodaniu do listy `rdfs:label` i `rdfs:comment`](annotations/) | 14/14 | 23/23 | 64/64 | 42/42 | **143/143** |

### Warianty z tą samą listą propozycji BGE-M3

- **[Schemat i ontologia](../benchmark_matcher.py#L81-L104)** — GPT dostał nazwy pozostałych kolumn, klucze główne i obce oraz informacje o tym, których klas dotyczą właściwości i jakie wartości przyjmują.
- **[Statystyki](../benchmark_matcher.py#L107-L119)** — do wariantu podstawowego dodaliśmy m.in. liczbę braków, liczbę różnych wartości i zakresy dat z JSON-a.

### Wnioski

GPT uzyskał o 7 trafień więcej niż wybór pierwszej propozycji BGE-M3. Schemat i statystyki nie poprawiły wyniku, bo na pierwotnych listach brakowało trzech poprawnych odpowiedzi. W obu wariantach dla `program_committees.label` w SIGKDD GPT zamiast błędnego `Name` wskazał brak dopasowania.

## 2. Rozszerzenie listy o `rdfs:label` i `rdfs:comment`

**[Baseline LLM4VKG](baseline/) — 140/143.** GPT mógł wybierać spośród 11 właściwości danych w CMT i 18 w SIGKDD. W trzech zapytaniach RODI poprawną odpowiedzią była **adnotacja RDFS**. To osobny rodzaj właściwości, który kod LLM4VKG pomija już przy tworzeniu listy dla BGE-M3.

- **`rdfs:label`** to nazwa obiektu. W obu zapytaniach Q28 zwraca nazwę komitetu programowego.
- **`rdfs:comment`** to opis tekstowy. W CMT Q38 zwraca treść recenzji.

**[Nasz wariant](annotations/) — 143/143.** Po analizie błędów [dopisaliśmy obie adnotacje do listy każdej kolumny](../benchmark_matcher.py#L48-L56) i powtórzyliśmy test na tych samych danych.

| Zapytanie RODI | Kolumna SQL | Baseline LLM4VKG | GPT po rozszerzeniu listy (zgodnie ze SPARQL) |
| --- | --- | --- | --- |
| [CMT Q28](../../../datasets/rodi/cmt_structured/queries/Q28.qpair) | `ProgramCommittee.label` | [brak dopasowania](baseline/cmt_structured.json#L61-L64) | [`rdfs:label`](annotations/cmt_structured.json#L61-L64) |
| [CMT Q38](../../../datasets/rodi/cmt_structured/queries/Q38.qpair) | `Review.comment` | [`review`](baseline/cmt_structured.json#L65-L68) | [`rdfs:comment`](annotations/cmt_structured.json#L65-L68) |
| [SIGKDD Q28](../../../datasets/rodi/sigkdd_renamed/queries/Q28.qpair) | `program_committees.label` | [`Name`](baseline/sigkdd_renamed.json#L97-L100) | [`rdfs:label`](annotations/sigkdd_renamed.json#L97-L100) |

W [odpowiedzi GPT dla CMT Q28](annotations/cmt_structured.json#L61-L64) wartość `"label"` w polu `target_concept` oznacza wybraną właściwość `rdfs:label`. Osobne pole `label` zawiera ocenę dopasowania.

### Wnioski

Dodanie dwóch adnotacji podniosło wynik ze 140/143 do 143/143. Ten sam matcher poprawnie dopasował trzy brakujące kolumny i zachował wszystkie wcześniejsze trafienia. Problem nie wynika z Matchera tylko Retrievera, który nie znajduje odpowiednich kolumn.

## 3. Odwrotny kierunek dopasowania

**[Baseline LLM4VKG](baseline/) — 140/143.** GPT dobiera jedno pojęcie do tabeli lub kolumny.

**[Nasz wariant](reverse/) — 138/143.** [Skrypt grupuje te same propozycje BGE-M3 według pojęcia](../benchmark_matcher.py#L143-L182). GPT dostaje pojęcie i listę tabel lub kolumn, dla których BGE-M3 je zaproponował. Wskazuje wszystkie pasujące albo zwraca pustą listę.

- W SIGKDD dla `hasTitle` GPT [wybrał 2 z 9 kolumn](reverse/sigkdd_renamed.json#L132-L135) — `abstracts.title` i `papers.title`.
- W CMT dla `name` GPT [nie wskazał żadnej kolumny](reverse/cmt_structured.json#L96). W podstawowym wariancie poprawnie przypisał `name` do `Person.name` i `Conference.name`. Stąd spadek z 12/14 do 10/14.

Gdy GPT przypisuje jednej kolumnie kilka pojęć, do oceny trafia to, które BGE-M3 umieścił najwyżej.

### Wnioski

Odwrócenie kierunku obniżyło wynik ze 140/143 do 138/143. Oba trafienia straciliśmy w CMT, gdy GPT pominął dwie kolumny odpowiadające `name`. W pozostałych bazach wynik się nie zmienił.

[Wyniki według bazy](metrics.csv) · [Każde dopasowanie](predictions.csv) · [Same kolumny](column_metrics.csv)

## 4. Weryfikacja dopasowań na 16 kolumnach CMT i SIGKDD

Użyliśmy pierwotnych list kandydatów z sekcji 1. Sprawdziliśmy, które metody eliminują błędne propozycje GPT bez utraty poprawnych dopasowań.

| Metoda | Trafienia | Błędne pary | F1 |
| --- | ---: | ---: | ---: |
| [**Baseline LLM4VKG**](https://www.ijcai.org/proceedings/2025/0525.pdf#page=4) — tylko pary, którym GPT przypisał wysoką zgodność | 13 | 0 | 0,897 |
| Wszystkie wskazania GPT, również te z umiarkowaną zgodnością | 13 | 2 | 0,839 |
| Połączenie propozycji z obu kierunków bez duplikatów | 13 | 2 | 0,839 |
| [Parciak](https://vldb.org/workshops/2024/proceedings/TaDA/TaDA.8.pdf#page=3) — GPT trzy razy ocenia każdą parę kolumna–właściwość. Wymagane co najmniej dwa głosy „tak” | 13 | 1 | 0,867 |
| [KROMA](https://arxiv.org/pdf/2507.14032#page=8) — ponowna ocena 15 propozycji z uwzględnieniem powiązanych tabel i właściwości. Wymagane „tak” z pewnością co najmniej 8,5/10 | 13 | 0 | 0,897 |

### Wnioski

**W tym teście nie da się poprawić wyniku baseline’u (F1 = 0,897), ponieważ dla 3 z 16 kolumn retriever nie zwraca poprawnego dopasowania, a pozostałe 13 matcher już dopasował poprawnie.**

[Wyniki według bazy](papers/metrics.csv) · [Głosy i oceny dla każdej pary](papers/pairs.csv)

## 5. Statystyki po ukryciu nazw kolumn

We wszystkich wariantach [ukryliśmy nazwy 103 kolumn](../benchmark_matcher.py#L59-L77), np. `employees.birth_date` → `employees.field_11`. **Baseline tego testu** to GPT bez statystyk i przykładów. Model widział nazwę tabeli, numer kolumny, typ SQL i tę samą dla całej bazy listę właściwości danych oraz obu adnotacji RDFS.

| Wariant | CMT | SIGKDD | Chinook | Northwind | Razem |
| --- | ---: | ---: | ---: | ---: | ---: |
| [**Baseline** — bez statystyk i przykładów](masked/) | 1/7 | 2/9 | 42/53 | 21/34 | **66/103** |
| [Statystyki kolumny](masked_stats/) | 4/7 | 2/9 | 53/53 | 31/34 | 90/103 |
| [Format przykładowych wartości](masked_examples/) | 5/7 | 4/9 | 42/53 | 26/34 | 77/103 |
| [Statystyki i format wartości](masked_both/) | 5/7 | 2/9 | 53/53 | 33/34 | 93/103 |

W przykładach zastąpiliśmy litery przez `x` i cyfry przez `0`, zachowując interpunkcję.

**Northwind.** GPT uznał `field_11` za [datę zatrudnienia](masked/northwind.json#L53-L56). Gdy zobaczył też statystyki, w tym zakres dat 1937–1966, [poprawnie wskazał datę urodzenia](masked_stats/northwind.json#L53-L56).

### Wpływ kolejności kolumn

Przetasowaliśmy kolumny przed nadaniem numerów. Baseline i wariant ze statystykami dostały te same kolumny w tej samej nowej kolejności.

| Wariant | CMT | SIGKDD | Chinook | Northwind | Razem |
| --- | ---: | ---: | ---: | ---: | ---: |
| [**Baseline po przetasowaniu** — bez statystyk i przykładów](masked_shuffled/) | 3/7 | 2/9 | 0/53 | 0/34 | **5/103** |
| [Po przetasowaniu ze statystykami](masked_shuffled_stats/) | 5/7 | 2/9 | 0/53 | 24/34 | 31/103 |

### Wnioski

Po dodaniu statystyk liczba trafień wzrosła **z 66 do 90** w pierwotnej kolejności i **z 5 do 31** po przetasowaniu.

W CMT i Northwind statystyki pomogły w obu kolejnościach. W Chinook po przetasowaniu GPT wskazał brak dopasowania dla wszystkich 53 kolumn, nawet ze statystykami. Każdy wariant wykonaliśmy raz, więc trudno oddzielić wpływ kolejności od zmienności odpowiedzi modelu.

[Wyniki sześciu wariantów](masked_metrics.csv) · [Odpowiedzi dla każdej kolumny](masked_predictions.csv) · [Uruchomienie](../README.md)

## Wniosek ogólny

**Przy oryginalnych nazwach tabel i kolumn dopasowanie badanych baz do ontologii wzorcowych było zbyt proste, żeby ocenić, czy nasze zmiany poprawiają skuteczność matchera LLM4VKG.** Baseline poprawnie rozwiązał wszystkie 140 przypadków, w których retriever zwrócił właściwą odpowiedź. Do porównania metod potrzebujemy trudniejszych przykładów, w których kilka pojęć z ontologii pasuje z nazwy, a dopiero dane lub powiązania między tabelami pozwalają wybrać właściwe.
