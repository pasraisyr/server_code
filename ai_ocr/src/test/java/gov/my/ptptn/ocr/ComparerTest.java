package gov.my.ptptn.ocr;

import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import static org.junit.jupiter.api.Assertions.assertEquals;

class ComparerTest {

    @ParameterizedTest
    @CsvSource(delimiter = '|', nullValues = "null", value = {
            "ic | 010203-14-5678 | 010203145678 | true",
            "ic | 010203145679 | 010203145678 | false",
            "name | Ali bin Abu | ALI BIN ABU | true",
            "name | null | ALI BIN ABU | null",
            "level | Bachelor of Science (Hons) | Degree | true",
            "level | Sarjana Muda | Master | false",
            "study_mode | Full-time | SEPENUH MASA | true",
            "study_mode | Open Distance Learning | PJJ | true",
            "duration | 3 1/2 years | 42 BULAN | true",
            "duration | 6 semesters | 36 BULAN | null",
            "duration | minimum 3 years | 36 BULAN | null",
            "intake | 12 OKTOBER 2026 | 2026-10-01 | true",
            "intake | 12/09/2026 | 2026-10-01 | false",
            "intake | Session 2026 | 2026-10-01 | null",
            "programme_name | Diploma in Nursing (R2/723) | DIPLOMA IN NURSING | true",
            "programme_name | Diploma in Nursing Science | DIPLOMA IN NURSING | false",
            "institution_name | Universiti Contoh, Kampus Utara | UNIVERSITI CONTOH | true",
            "institution_name | Kolej Satu | UNIVERSITI CONTOH | false"})
    void compares(String field, String found, String expected, Boolean result) {
        assertEquals(result, Comparer.compare(field, found, expected));
    }
}
