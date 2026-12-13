package lesstests;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

public final class PassingChecks {
    public static synchronized void passed(String location) {
        try {
            Files.writeString(Path.of(System.getenv("LESSTESTS_CHECKS")), location + "\n",
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
