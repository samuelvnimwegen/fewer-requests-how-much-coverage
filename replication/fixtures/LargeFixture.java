import java.awt.image.BufferedImage;
import java.awt.image.DataBufferByte;
import java.io.ByteArrayOutputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.Random;
import javax.imageio.IIOImage;
import javax.imageio.ImageIO;
import javax.imageio.ImageWriteParam;

class LargeFixture {
    public static void main(String[] args) throws Exception {
        Path output = Path.of(args[0]);
        int width = 21466;
        int height = 16981;
        BufferedImage image = new BufferedImage(width, height, BufferedImage.TYPE_BYTE_GRAY);
        byte[] pixels = ((DataBufferByte) image.getRaster().getDataBuffer()).getData();
        byte[] noise = new byte[width * 2000];
        new Random(5315).nextBytes(noise);
        System.arraycopy(noise, 0, pixels, 0, width * 805);
        var writer = ImageIO.getImageWritersByFormatName("jpeg").next();
        var params = writer.getDefaultWriteParam();
        params.setCompressionMode(ImageWriteParam.MODE_EXPLICIT);
        params.setCompressionQuality(0.90f);
        var bytes = new ByteArrayOutputStream();
        try (var stream = ImageIO.createImageOutputStream(bytes)) {
            writer.setOutput(stream);
            writer.write(null, new IIOImage(image, null, null), params);
        } finally {
            writer.dispose();
        }
        byte[] jpeg = bytes.toByteArray();
        if ((jpeg[3] & 255) != 224 || jpeg[5] != 16 || (jpeg[21] & 255) != 219) {
            throw new IllegalStateException("Unexpected JPEG header");
        }
        var digest = MessageDigest.getInstance("SHA-256");
        digest.update(jpeg, 0, 2);
        digest.update(jpeg, 20, jpeg.length - 20);
        String hash = HexFormat.of().formatHex(digest.digest());
        if (!hash.equals("a705393c09ca35ec2b992fbd8cc982d3cbd1b40c564cb68d2197338638c6c7a6")) {
            throw new IllegalStateException("The generated JPEG does not match the saved hash");
        }
        try (var stream = Files.newOutputStream(output, StandardOpenOption.CREATE_NEW, StandardOpenOption.WRITE)) {
            stream.write(jpeg, 0, 2);
            stream.write(jpeg, 20, jpeg.length - 20);
        }
        System.out.println("Synthetic fixture SHA256 " + hash);
    }
}
