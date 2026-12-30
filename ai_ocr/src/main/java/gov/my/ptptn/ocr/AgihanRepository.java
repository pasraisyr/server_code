package gov.my.ptptn.ocr;

import gov.my.ptptn.db.aop.UseDatabase;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.time.ZoneId;

/** myptptn: agihan_ppn, where the score is kept. */
@Repository
@UseDatabase("MYPT")
public class AgihanRepository {
    private final JdbcTemplate jdbc;

    public AgihanRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public boolean exists(long applicationId) {
        Integer n = jdbc.queryForObject("SELECT COUNT(*) FROM agihan_ppn WHERE application_id = ?",
                Integer.class, applicationId);
        return n != null && n > 0;
    }

    public int saveScore(long applicationId, String score) {
        return jdbc.update("UPDATE agihan_ppn SET ocrscore = ?, updated_at = ? WHERE application_id = ?", score,
                Timestamp.valueOf(LocalDateTime.now(ZoneId.of("Asia/Kuala_Lumpur"))), applicationId);
    }
}
