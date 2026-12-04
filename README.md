# InvenTree Part Import

Wtyczka InvenTree, która dodaje w **Admin Center → Data Import** nowy typ importu
**„Part + Manufacturer Part + Supplier Part + Parameters”**. Jeden wiersz pliku XLSX/CSV tworzy naraz:

| Kolumna        | Tworzy / ustawia                               |
|----------------|------------------------------------------------|
| Name           | Part – nazwa (wymagana)                        |
| Description    | Part – opis                                    |
| Component      | Part – flaga *component*                       |
| Assembly       | Part – flaga *assembly*                        |
| Purchasable    | Part – flaga *purchaseable*                    |
| Trackable      | Part – flaga *trackable*                       |
| Manufacturer   | Manufacturer Part – producent (nazwa firmy)    |
| MPN            | Manufacturer Part – numer producenta           |
| Supplier       | Supplier Part – dostawca (nazwa firmy)         |
| SKU            | Supplier Part – numer dostawcy                 |
| Link           | Supplier Part – link                           |
| *nazwa szablonu parametru* | Parametr części (np. `Pochodzi z UE`, `Kraj pochodzenia`, `Identyfikator kontroli obrotu`) |

Dodatkowo dostępne jest opcjonalne pole **Category**. Możesz je zmapować na kolumnę albo ustawić
jako wartość domyślną dla wszystkich wierszy na etapie mapowania kolumn.

Wtyczka korzysta ze standardowego mechanizmu importu InvenTree: wgranie pliku → mapowanie kolumn →
**tabela z podglądem wierszy** (walidacja, edycja, błędy w komórkach) → zatwierdzenie wybranych wierszy.
Typ importu nie pojawia się w przyciskach importu w tabelach części. Jest dostępny tylko w panelu administratora.

## Zasady

- **Parametry**: dla każdego włączonego Parameter Template z listy w ustawieniu *Imported parameters* wtyczka dodaje
  pole o tej samej nazwie. Kolumna pliku zostaje zmapowana automatycznie, gdy jej nagłówek jest identyczny
  z nazwą szablonu (wielkość liter nie ma znaczenia). Puste komórki nie tworzą parametru.
  - Szablony typu *checkbox* przyjmują `TRUE/FALSE`, `1/0`, `yes/no` i `tak/nie`.
  - Dla szablonów z listą wyborów wartość musi być jedną z nich (wielkość liter nie ma znaczenia).
  - Dla szablonów z jednostkami działa standardowa walidacja jednostek InvenTree.
- **Manufacturer / Supplier** są wyszukiwane po nazwie firmy (wielkość liter nie ma znaczenia), wśród firm
  oznaczonych odpowiednio jako producent / dostawca.
- MPN wymaga podania producenta (i odwrotnie). SKU wymaga podania dostawcy (i odwrotnie). Link wymaga podania dostawcy.
- Część z dostawcą musi mieć *Purchasable = TRUE*.
- Wiersz zostaje odrzucony jako duplikat, jeśli:
  - istnieje już część o tej samej nazwie (można to wyłączyć w ustawieniach),
  - u tego producenta istnieje już taki MPN,
  - u tego dostawcy istnieje już taki SKU.
- Wszystkie obiekty jednego wiersza powstają w jednej transakcji. Jeśli zapis się nie powiedzie, nic nie zostaje utworzone.
- Tryb „Update existing records” nie jest obsługiwany.

## Ustawienia wtyczki

| Ustawienie | Domyślnie | Opis |
|---|---|---|
| Imported parameters | `Pochodzi z UE; Kraj pochodzenia; Identyfikator kontroli obrotu` | Nazwy parametrów dostępnych w imporcie, oddzielone średnikami. Puste = wszystkie |
| Create missing companies | wył. | Tworzy brakującego producenta lub dostawcę zamiast zgłaszać błąd |
| Allow duplicate part names | wył. | Pozwala zaimportować część o nazwie, która już istnieje |
| Staff users only | wł. | Wiersze może zatwierdzać tylko użytkownik z dostępem do Admin Center |

## Instalacja (lokalny docker)

```bash
./deploy.sh
```

Skrypt kopiuje pakiet do `inventree-data/plugins/part_import` i restartuje serwer oraz worker.
Potem włącz wtyczkę w *Admin Center → Plugins*. Po włączeniu lub wyłączeniu wtyczki zrestartuj kontenery,
bo rejestr importu jest wczytywany przy starcie procesu.

## Jak to działa

Importer InvenTree rozpoznaje typy importu po serializerach zarejestrowanych w `importer.registry`.
Wtyczka rejestruje `PartFullImportSerializer` z lekką klasą zastępczą `PartFullImport` w roli modelu.
Nie tworzy żadnych tabel ani migracji. Uprawnienia są sprawdzane względem tabeli `part_part`, czyli roli *Part*.
