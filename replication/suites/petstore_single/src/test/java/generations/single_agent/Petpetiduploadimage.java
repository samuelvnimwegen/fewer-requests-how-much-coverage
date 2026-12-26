package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.io.File;
import java.util.Map;

public class Petpetiduploadimage extends RestAssuredClient {

    @Test
    public void uploadImageHappyPath() {
        File file = getFile("jpegImage.jpeg");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 2;
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithAdditionalMetadata() {
        File file = getFile("pngImage.png");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 3;
        Map<String, Object> params = Map.of("additionalMetadata", "Test metadata");
        Response response = post("/pet/" + petId + "/uploadImage", params, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithoutFile() {
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 4;
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithUnsupportedFileFormat() {
        File file = getFile("unsupportedformat.txt");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 5;
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithLargeFile() {
        File file = getFile("largeImage.jpg");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 6;
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithInvalidPetId() {
        File file = getFile("smallImage.png");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = -1; // Invalid petId
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void uploadImageWithNonExistentPetId() {
        File file = getFile("smallImage.png");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 999999; // Assuming this petId does not exist
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void uploadImageWithoutContentTypeHeader() {
        File file = getFile("jpegImage.jpeg");
        int petId = 7;
        Response response = post("/pet/" + petId + "/uploadImage", null, null, file);
        Assert.assertEquals(response.getStatusCode(), 415);
    }
}