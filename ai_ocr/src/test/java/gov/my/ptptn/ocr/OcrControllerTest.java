package gov.my.ptptn.ocr;

import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.Map;

import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

class OcrControllerTest {
    private final OcrService service = mock(OcrService.class);

    private MockMvc mvc(String key) {
        return MockMvcBuilders.standaloneSetup(new OcrController(service, key)).build();
    }

    @Test
    void needsTheKey() throws Exception {
        mvc("k").perform(post("/ocr?application_id=7")).andExpect(status().isUnauthorized());
        mvc("k").perform(post("/ocr?application_id=7").header("X-Api-Key", "x")).andExpect(status().isUnauthorized());
        mvc("").perform(post("/ocr?application_id=7").header("X-Api-Key", "")).andExpect(status().isUnauthorized());
        verifyNoInteractions(service);
    }

    @Test
    void acceptsBothPathsAndRejectsABadId() throws Exception {
        when(service.run(anyLong())).thenReturn(new OcrService.Result(7, "100", 1, "text", Map.of(), Map.of(), Map.of()));
        mvc("k").perform(post("/ocr?application_id=7").header("X-Api-Key", "k")).andExpect(status().isOk());
        mvc("k").perform(post("/?application_id=7").header("X-Api-Key", "k")).andExpect(status().isOk());
        mvc("k").perform(post("/ocr?application_id=abc").header("X-Api-Key", "k")).andExpect(status().isBadRequest());
        mvc("k").perform(post("/ocr").header("X-Api-Key", "k")).andExpect(status().isBadRequest());
    }
}
