package gov.my.ptptn.ocr;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.*;

class OcrServiceTest {
    private final AgihanRepository agihan = mock(AgihanRepository.class);
    private final ApplicationRepository applications = mock(ApplicationRepository.class);
    private final InstitutionRepository institutions = mock(InstitutionRepository.class);
    private final LetterStore letters = mock(LetterStore.class);
    private final PdfReader pdfs = mock(PdfReader.class);
    private final PtgpuClient ptgpu = mock(PtgpuClient.class);
    private final ObjectMapper json = new ObjectMapper();
    private final OcrService service = new OcrService(agihan, applications, institutions, letters, pdfs, ptgpu, json, 1);

    @BeforeEach
    void application() {
        when(agihan.exists(7)).thenReturn(true);
        when(agihan.saveScore(anyLong(), anyString())).thenReturn(1);
        when(applications.find(7)).thenReturn(Optional.of(new ApplicationRepository.Application("010203145678",
                "ALI BIN ABU", "K1", "SEPENUH MASA - DIPLOMA NURS", "C1", "1", "2", "3 TAHUN", "2026-10-01 00:00:00",
                "/myptptn/uploads/a.pdf")));
        when(institutions.institution("K1")).thenReturn("KOLEJ CONTOH");
        when(institutions.course("K1", "C1")).thenReturn("SEPENUH MASA - DIPLOMA NURSING");
        when(letters.get(any())).thenReturn(new byte[1]);
    }

    private void letter(String text, String... answers) throws Exception {
        when(pdfs.read(any())).thenReturn(new PdfReader.Letter(text, text.isEmpty() ? List.of("AA==") : List.of()));
        var stub = when(ptgpu.ask(any()));
        for (String answer : answers) {
            stub = stub.thenReturn(json.readTree(answer));
        }
    }

    @Test
    void savesThePercentageOfFieldsTheLetterSupports() throws Exception {
        letter("", "{\"name\":\"Ali bin Abu\",\"ic\":\"010203-14-5678\",\"institution_name\":\"Kolej Contoh\","
                + "\"programme_name\":\"Diploma Nursing\",\"level\":\"Diploma\",\"study_mode\":\"Full time\","
                + "\"duration\":\"2 years\",\"intake\":\"October 2026\"}");
        OcrService.Result result = service.run(7);
        assertEquals("87.5", result.ocrscore());
        assertEquals(false, result.match().get("duration"));
        verify(agihan).saveScore(7, "87.5");
    }

    @Test
    void translationsAreSettledByTheModelAndAnIcInTheTextCounts() throws Exception {
        letter("No. K/P: 010203-14-5678", "{\"ic\":\"99\",\"programme_name\":\"Diploma Kejururawatan\"}",
                "{\"same\":true}");
        OcrService.Result result = service.run(7);
        assertEquals("010203145678", result.extracted().get("ic"));
        assertEquals("100", result.ocrscore());
        verify(ptgpu, times(2)).ask(any());
    }

    @Test
    void writesNothingWhenNothingCanBeCompared() throws Exception {
        letter("", "{}");
        assertNull(service.run(7).ocrscore());
        verify(agihan, never()).saveScore(anyLong(), any());
    }

    @Test
    void refusesUnknownApplicationsBeforeUsingTheGpu() {
        OcrException e = assertThrows(OcrException.class, () -> service.run(8));
        assertEquals(HttpStatus.NOT_FOUND, e.status);
        verifyNoInteractions(ptgpu, letters);
    }

    @Test
    void aFailureFreesTheSlotAndKeepsTheOldScore() {
        when(letters.get(any())).thenThrow(new OcrException(HttpStatus.BAD_GATEWAY, "down"));
        assertThrows(OcrException.class, () -> service.run(7));
        assertEquals("down", assertThrows(OcrException.class, () -> service.run(7)).getMessage());
        verify(agihan, never()).saveScore(anyLong(), any());
    }

    @Test
    void scoresFitFourCharacters() {
        for (int compared = 1; compared <= 8; compared++) {
            for (int correct = 0; correct <= compared; correct++) {
                Map<String, Boolean> match = new HashMap<>();
                for (int i = 0; i < compared; i++) {
                    match.put("f" + i, i < correct);
                }
                String score = OcrService.score(match);
                assertTrue(score.length() <= 4, score);
            }
        }
    }
}
