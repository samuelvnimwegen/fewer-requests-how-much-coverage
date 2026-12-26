
/// One request. A panic or a dropped call also ends in `drop`, and then the status stays 0.
struct Row {
    file: std::ffi::OsString,
    sent: String,
    status: u16,
    answer: String,
}

impl Row {
    fn new(
        file: std::ffi::OsString,
        method: impl std::fmt::Display,
        target: impl std::fmt::Display,
        body: &[u8],
    ) -> Self {
        Self {
            file,
            sent: format!("{method}\t{target}\t{}", Self::hex(body)),
            status: 0,
            answer: String::new(),
        }
    }

    fn answer(mut self, status: u16, body: &[u8]) {
        self.status = status;
        self.answer = Self::hex(body);
    }

    fn hex(bytes: &[u8]) -> String {
        bytes.iter().map(|byte| format!("{byte:02x}")).collect()
    }
}

impl Drop for Row {
    fn drop(&mut self) {
        let line = format!("{}\t{}\t{}\n", self.sent, self.status, self.answer);
        let file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.file);
        std::io::Write::write_all(&mut file.expect("lesstests file"), line.as_bytes())
            .expect("lesstests row");
    }
}
