package gov.my.ptptn.ocr;

import org.apache.sshd.common.file.virtualfs.VirtualFileSystemFactory;
import org.apache.sshd.common.session.Session;
import org.apache.sshd.common.session.SessionListener;
import org.apache.sshd.server.SshServer;
import org.apache.sshd.server.keyprovider.SimpleGeneratorHostKeyProvider;
import org.apache.sshd.sftp.server.SftpSubsystemFactory;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.http.HttpStatus;
import org.springframework.mock.env.MockEnvironment;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

/** Against a real SFTP server in the test. */
class LetterStoreTest {
    private static final String LETTER = "/myptptn/uploads/a.pdf";

    @TempDir
    Path root;
    private final AtomicInteger logins = new AtomicInteger();
    private SshServer server;
    private LetterStore store;

    @BeforeEach
    void start() throws Exception {
        Files.createDirectories(root.resolve("storage/myptptn/uploads"));
        Files.writeString(root.resolve("storage" + LETTER), "letter");
        server = SshServer.setUpDefaultServer();
        server.setHost("127.0.0.1");
        server.setKeyPairProvider(new SimpleGeneratorHostKeyProvider());
        server.setPasswordAuthenticator((user, password, session) -> "p".equals(password));
        server.setFileSystemFactory(new VirtualFileSystemFactory(root));
        server.setSubsystemFactories(List.of(new SftpSubsystemFactory()));
        server.addSessionListener(new SessionListener() {
            @Override
            public void sessionCreated(Session session) {
                logins.incrementAndGet();
            }
        });
        server.start();
        store = new LetterStore(new MockEnvironment().withProperty("file.server.host", "127.0.0.1")
                .withProperty("file.server.port", String.valueOf(server.getPort()))
                .withProperty("file.server.username", "u").withProperty("file.server.password", "p"));
    }

    @AfterEach
    void stop() throws Exception {
        store.close();
        server.stop(true);
    }

    @Test
    void reusesTheConnectionAlsoAfterAMissingFile() {
        assertEquals("letter", new String(store.get(LETTER)));
        OcrException e = assertThrows(OcrException.class, () -> store.get("/myptptn/uploads/none.pdf"));
        assertEquals(HttpStatus.NOT_FOUND, e.status);
        assertEquals("letter", new String(store.get(LETTER)));
        assertEquals(1, logins.get());
    }

    @Test
    void reconnectsWhenTheServerDroppedTheConnection() {
        store.get(LETTER);
        server.getActiveSessions().forEach(s -> s.close(true));
        assertEquals("letter", new String(store.get(LETTER)));
        assertEquals(2, logins.get());
    }

    @Test
    void reportsAFileServerThatIsDown() throws Exception {
        store.get(LETTER);
        server.stop(true);
        assertEquals(HttpStatus.BAD_GATEWAY, assertThrows(OcrException.class, () -> store.get(LETTER)).status);
    }

    @Test
    void refusesPathsOutsideTheUploads() {
        for (String path : List.of("/etc/passwd", "/myptptn/uploads/../../a.pdf", "/myptptn/uploads/a.txt")) {
            assertThrows(OcrException.class, () -> store.get(path));
        }
        assertEquals(0, logins.get());
    }
}
