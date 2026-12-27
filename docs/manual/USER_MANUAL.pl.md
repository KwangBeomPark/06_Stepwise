# 📘 Podręcznik Użytkownika Stepwise (Instrukcja Obsługi)

*Przeczytaj w innych językach: [English](USER_MANUAL.md) | [Polski (Polska)](USER_MANUAL.pl.md) | [한국어](USER_MANUAL.ko.md)*

---

## 💡 1. Czym jest Stepwise? (Podsumowanie w 30 sekund)

**Stepwise** to niezawodny asystent automatyzacji procesów biurowych i produkcyjnych dla systemu Windows. Zastępuje człowieka w żmudnym, powtarzalnym wprowadzaniu danych z arkuszy Excel/CSV do systemów korporacyjnych (takich jak **SAP GUI, systemy ERP, programy księgowe czy wewnętrzne portale webowe**), precyzyjnie symulując ruchy myszy i naciśnięcia klawiatury.

### ❓ Czym różni się od zwykłych makr i ciężkich systemów RPA?

| Cecha | Zwykłe makra klawiatury/myszy | Automatyzacja Stepwise |
| :--- | :--- | :--- |
| **Opóźnienia sieci/systemu** | Klika na oślep bez sprawdzania, powodując **błędy, klikanie w złe pola lub awarie** | Sprawdza stan ekranu za pomocą analizy obrazu (`Guard`) i czeka na pojawienie się okna |
| **W razie niespodziewanego błędu** | Kontynuuje działanie, prowadząc do **utraty danych lub duplikatów** | Natychmiast zatrzymuje pracę (`Fail-Fast`) i wskazuje dokładną przyczynę problemu |
| **Oryginalny plik Excel** | Ryzyko uszkodzenia lub nadpisania pliku źródłowego | **Nigdy nie modyfikuje pliku źródłowego**; wyniki zapisuje w osobnym pliku CSV |
| **Zatrzymanie awaryjne** | Trudne do przerwania w trakcie pętli | Natychmiastowe zatrzymanie klawiszem **F12** (GUI i CLI blokują uruchomienie, jeśli rejestracja F12 się nie powiedzie) |
| **Uprawnienia instalacji** | Wymaga uprawnień administratora IT (Admin) | Działa od razu ze **standardowymi uprawnieniami użytkownika (Non-Admin)** |

---

## 🚀 2. Szybki start w 5 minut (Twoja pierwsza automatyzacja)

Uruchamiasz Stepwise po raz pierwszy? Wykonaj te proste kroki, aby połączyć plik Excel i w 5 minut stworzyć pierwsze działające makro!

```
[ Schemat postępowania ]
1. Wybierz plik Excel  ➡️  2. Poznaj 3 sekcje  ➡️  3. Dodaj kliknięcie i tekst  ➡️  4. Uruchom i sprawdź
```

### Krok 1: Wczytanie pliku danych Excel lub CSV
1. W panelu **[Data Preview]** kliknij **[Choose Data File...]** lub przeciągnij i upuść plik `.xlsx` / `.csv` bezpośrednio na panel.
   - Przykładowe kolumny: `KodDostawcy`, `NumerArtykulu`, `Ilosc`, `Cena`.
2. W pasku opcji możesz wybrać **arkusz i wiersz nagłówka** (Excel) lub **kodowanie i separator** (CSV), a następnie kliknąć **[Apply]**. *(Jeśli zapisane opcje nie pasują do nowego pliku, program zaproponuje ponowne otwarcie z ustawieniami domyślnymi.)*
3. Dane pojawią się w tabeli poniżej, a u góry wyświetlą się przewijane poziomo przyciski zmiennych (`[+ {KodDostawcy}]`, `[+ {Ilosc}]`), **podsumowanie statusów** i **filtr statusu** (`All / Failed / Incomplete / Done / Skipped`).

---

### Krok 2: Zrozumienie 3 sekcji przepływu (Pipeline)
W głównym oknie drzewa akcji znajdują się 3 kluczowe sekcje:

1. **📁 SETUP (Wykonywane raz na początku)**:
   - Działania przygotowawcze (np. aktywacja okna ERP, wpisanie kodu transakcji T-Code lub przejście do ekranu wprowadzania).
2. **📁 PER ROW (Powtarzane dla każdego wiersza Excela)**:
   - **Główny silnik automatyzacji.** Krok po kroku wykonuje operacje dla wiersza 1, wiersza 2, wiersza 3 itd. Tutaj umieszczasz kliknięcia i wprowadzanie danych.
3. **📁 CLEANUP (Wykonywane raz na zakończenie)**:
   - Działania końcowe po przetworzeniu wszystkich wierszy (np. zamknięcie okna transakcji, zapis podsumowania lub powiadomienie o sukcesie).

---

### Krok 3: Dodawanie kliknięć myszą i wpisywania tekstu

#### ① Kliknięcie w pole wprowadzania
1. Kliknij przycisk **[+ Click]** w lewym dolnym rogu drzewa akcji.
2. W sekcji `PER ROW` pojawi się nowa akcja kliknięcia.
3. W panelu właściwości **[Properties]** po prawej stronie kliknij przycisk **[Pick (F8)]**.
4. Kursor zmieni się w celownik. **Kliknij wybrane pole w programie ERP na ekranie**. Współrzędne X i Y zostaną pobrane automatycznie!

#### ② Wpisywanie danych z kolumny Excela
1. Kliknij przycisk **[+ Type]** w lewym dolnym rogu.
2. W prawym panelu właściwości kliknij pole `Text to type:`.
3. Kliknij niebieski przycisk zmiennej `[+ {KodDostawcy}]`. Wartość `{KodDostawcy}` zostanie od razu wstawiona.
4. *Wskazówka*: Możesz łączyć zmienne ze stałym tekstem, np. `{KodDostawcy} - Zamówienie`.

#### ③ Klawisze Enter i Tab
1. Aby przejść do kolejnego pola, kliknij **[+ Key]** i wybierz klawisz `Tab` lub `Enter`.

---

### Krok 4: Uruchomienie i zatrzymanie awaryjne

1. Kliknij zielony przycisk **[▶ Run]** w górnym pasku (lub naciśnij **F5**).
2. Stepwise zacznie pobierać dane od pierwszego wiersza i automatycznie wprowadzać je do systemu.
3. **🚨 Zatrzymanie awaryjne (F12)**:
   - Jeśli cokolwiek pójdzie nie tak lub zechcesz natychmiast zatrzymać proces, naciśnij klawisz **`F12`** na klawiaturze.
   - Naciśnięcie `F12` podczas odliczania lub wykonywania bezpiecznie przerywa bieg ze statusem `Interrupted`. Jeśli inny program blokuje klawisz `F12`, GUI i CLI nie uruchomią makra.

---

## 🛡️ 3. Wbudowane zabezpieczenia wizualne (Guard & Verify)

W systemach korporacyjnych zdarzają się opóźnienia sieciowe, wskaźniki ładowania lub nagłe okna dialogowe. Zabezpieczenia wizualne Stepwise chronią przed błędnym kliknięciem i bezpiecznie zatrzymują proces w razie niezgodności:

### 1) Guard (Kontrola wstępna): „Sprawdź, czy okno jest otwarte przed kliknięciem!”
- Rozwiń sekcję **`▸ Advanced checks`** w dolnej części panelu właściwości.
- W wierszu **Guard** kliknij **[📷 Capture]** — ekran zostanie zamrożony. *(Skrót `F9` służy wyłącznie do przechwytywania głównego obrazu akcji obrazkowych.)*
- **Zaznacz myszą charakterystyczny fragment (np. nagłówek okna lub ikonę)** potwierdzający gotowość ekranu. W panelu pojawi się **klikalna miniatura podglądu** (kliknij, aby powiększyć).
- **Działanie**: Stepwise upewni się, że wskazany element jest widoczny przed kliknięciem. Jeśli system się ładuje, program poczeka; po przekroczeniu limitu czasu bezpiecznie się zatrzyma.

### 2) Verify (Weryfikacja końcowa): „Potwierdź zapis przed przejściem do kolejnego wiersza!”
- Na akcji kliknięcia „Zapisz” użyj **[📷 Capture]** w wierszu **Verify** i zaznacz komunikat potwierdzający zapis (np. *"Dokument został pomyślnie zaksięgowany"*).
- **Działanie**: Program przejdzie do kolejnego wiersza dopiero po potwierdzeniu zapisu na ekranie.

### 3) Obszar wyszukiwania i wiele monitorów
- Przechwycenie `F9` zapisuje dokładny obszar na wybranym monitorze (klawisz `Tab` przełącza monitory).
- Gdy obszar wyszukiwania jest wyczyszczony, **kliknięcia obrazu, oczekiwanie, Guard i Verify** przeszukują **monitor główny** (ochrona przed kliknięciem na innym ekranie), natomiast **oczekiwanie na zniknięcie obrazu (`wait_image_gone`)** sprawdza **wszystkie monitory**, aby okno na drugim ekranie nie powodowało fałszywego sukcesu.
- Nowo przechwycone (`F9`) kroki `wait_image_gone` automatycznie dodają **40 px marginesu** (w granicach monitora) do obszaru wyszukiwania na wypadek drobnego przesunięcia okna.

---

## 📊 4. Masowe przetwarzanie, wyniki i ochrona przed duplikatami

1. **Pełna ochrona pliku źródłowego**:
   - Stepwise nigdy nie modyfikuje ani nie nadpisuje oryginalnego pliku Excel/CSV.
2. **Raport CSV w czasie rzeczywistym i zrzuty błędów ze wszystkich monitorów**:
   - Podczas pracy na bieżąco zapisywany jest plik `<NazwaMakra>__<NazwaPliku>__results.csv`.
   - Dla każdego wiersza zapisywany jest status `Done`, `Failed` lub `Interrupted`, skrót (hash) danych, czas trwania oraz przyczyna błędu. *(Wiersze oznaczone jako `Skipped` są pomijane przed uruchomieniem i nie trafiają do CSV, ale są uwzględniane w eksporcie wyników do Excela.)*
   - W razie błędu zapisywany jest zrzut ekranu obejmujący **wszystkie monitory**, widoczny jako **klikalna miniatura** w oknie podsumowania.
3. **Ochrona ukończonych wierszy i wznawianie (Resume)**:
   - Po ponownym uruchomieniu aplikacji lub przeładowaniu pliku danych kliknięcie **[▶ Run]** lub **[⏰ Schedule]** sprawdza historię w CSV i pyta, czy **wykluczyć wcześniej ukończone wiersze (`Done`)** o zgodnym numerze i hashu danych (**[Exclude Completed & Continue]** / **[Run From Scratch]** / **[Cancel]**).
   - Jeśli wartości ukończonych wierszy się zmieniły lub pliku historii nie można odczytać, program wyświetla ostrzeżenie przed kontynuacją.
   - Menu prawego przycisku na wierszu oferuje: **[Retry this row]** (przywraca status `Pending`), **[Run only this row]** (pyta o potwierdzenie dla wiersza `Done`), **[Skip this row]** oraz **[Mark as Done]**.

---

## ⚡ 5. Regulacja prędkości i porady praktyczne

### 1) Praca przy wolnym łączu sieciowym
- Wybierz prędkość w oknie **kontroli wstępnej (Preflight Dialog)** po kliknięciu **[▶ Run]** lub w oknie **harmonogramu nocnego**:
  - **Normal**: Standardowa prędkość optymalna (Zalecana).
  - **Slow (+0.5s)**: Dodatkowe 0,5 sekundy odstępu między krokami.
  - **Very slow (+1.0s)**: Dodatkowa 1 sekunda odstępu przy dużych opóźnieniach serwera.

### 2) Rozdzielczość ekranu i stała pozycja okien
- Zadbaj o to, aby okno programu docelowego (np. SAP) znajdowało się zawsze w tej samej pozycji i rozmiarze (np. zmaksymalizowane).
- Dolny pasek stanu porównuje bieżącą rozdzielczość i skalę DPI z profilem ekranu odniesienia makra (domyślnie `1920x1080 @100%`).

---

## ✨ 6. Kluczowe funkcje edycji i bezpieczeństwa (v0.5.2)

- **Wygodna edycja**: Cofnij/Ponów (`Ctrl+Z` / `Ctrl+Y`), przeciąganie kroków (**Drag & Drop**), grupowanie/rozgrupowywanie, wyszukiwanie i **filtry drzewa kroków** (`All / Guard·Verify / Disabled / Uses variables`), **Rozwiń / Zwiń wszystko**, przełączanie aktywności klawiszem **`Space`** oraz test pojedynczego kroku.
- **Podgląd obrazów, menu i skróty**:
  - Kliknij miniaturę obrazu w panelu właściwości lub podsumowaniu wykonania, aby otworzyć pełny podgląd.
  - Menu **Macro** (`Save`, `Save As Ctrl+Shift+S`, `Import .swm/.json`, `Export .swm`) oraz **Help** (`Open User Manual`, `Keyboard Shortcuts F1`, `About`, `Check for Updates`). Nowy zapis, Zapisz jako i Eksport używają bezpiecznych pakietów `.swm`.
- **Wiele monitorów i wyrównywanie okien**:
  - Podczas przechwytywania (`F8`, `Ctrl+F8`, `F9` dla akcji obrazkowych) naciśnij **`Tab`**, aby przełączyć aktywny monitor (obsługa mieszanego DPI).
  - Dodaj krok **Window Bounds (`window_set_bounds`)** w sekcji `SETUP`, aby automatycznie ustawić okno docelowe w stałej pozycji i rozmiarze.
- **Kontrola wykonania i harmonogram nocny**:
  - **`F11`** wstrzymuje/wznawia działanie, a **`F12`** natychmiast je zatrzymuje.
  - **Harmonogram nocny (Armed Mode)** z **Anti-Lock Jiggler** wspiera bezobsługowe uruchomienia na Cloud PC; opcja **resetowania ukończonych wierszy jest domyślnie wyłączona** i ostrzega przy włączeniu. Powiadomienia **Webhook** konfiguruje się w **`Settings` → zakładka `Notifications`**.
- **Współpraca w folderach sieciowych i eksport Excel**:
  - Pliki blokady `.lock` chronią przed równoczesnym nadpisaniem; w folderach tylko do odczytu makro otwiera się w trybie **`[Read-Only]`** i proponuje zapisanie kopii `.swm`.
  - Wyniki wykonania (z godziną ukończenia i przyczyną błędu dla każdego wiersza) można wyeksportować do nowego pliku Excel (`.xlsx`).
- **Motywy, języki i weryfikowane aktualizacje**:
  - Przełączaj motyw ciemny/jasny oraz język (EN/KO) bezpośrednio na pasku narzędzi i sprawdzaj aktualizacje z weryfikacją podpisu Authenticode w menu Pomoc.

---

## ❓ Najczęściej zadawane pytania (FAQ)

**P1. Czy mogę wpisać hasło do kroków makra?**  
> ⚠️ **Zdecydowanie odradzamy.** Ze względów bezpieczeństwa korporacyjnego nie należy zapisywać haseł otwartym tekstem w makrach. Zaloguj się ręcznie do systemu przed uruchomieniem Stepwise.

**P2. Polskie znaki diakrytyczne (ą, ę, ś, ć, ż, ź) wpisują się niepoprawnie.**  
> W panelu właściwości kroku `+ Type` zmień tryb wpisywania (Typing mode) na **`Paste (Clipboard)`**. Stepwise użyje schowka Windows, co gwarantuje 100% poprawne wklejenie znaków Unicode we wszystkich językach.

**P3. Czy mogę pracować na komputerze w trakcie działania Stepwise?**  
> Ponieważ Stepwise bezpośrednio steruje fizycznym kursorem myszy i klawiaturą, poruszanie myszką może zmienić punkt kliknięcia. Na czas działania automatyzacji zalecamy zrobienie krótkiej przerwy na kawę lub korzystanie z drugiego monitora/laptopa!
