package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.io.File;
import java.util.Map;


public class Petpetid extends RestAssuredClient {

    @Test
    public void getPetByIdValid1() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        int petId = 1;
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate the pet object
    }

    @Test
    public void getPetByIdValid2() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        int petId = 2;
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate the pet object
    }

    @Test
    public void getPetByIdInvalid() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        String petId = "invalid_id";
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void createPetValid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"name\": \"Buddy\", \"tag\": \"dog\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 201);
        // Additional assertions can be added to validate the created pet object
    }

    @Test
    public void createPetInvalid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"name\": \"\", \"tag\": \"dog\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updatePetValid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        int petId = 1;
        String requestBody = "{\"name\": \"Buddy Updated\", \"tag\": \"dog\"}";
        Response response = put("/pet/" + petId, null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate the updated pet object
    }

    @Test
    public void updatePetInvalid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String petId = "invalid_id";
        String requestBody = "{\"name\": \"Buddy Updated\", \"tag\": \"dog\"}";
        Response response = put("/pet/" + petId, null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deletePetValid() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        int petId = 1;
        Response response = delete("/pet/" + petId, null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void deletePetInvalid() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        String petId = "invalid_id";
        Response response = delete("/pet/" + petId, null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void createPetWithImageValid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"name\": \"Fluffy\", \"tag\": \"cat\", \"image\": \"jpegImage.jpeg\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 201);
        // Additional assertions can be added to validate the created pet object
    }

    @Test
    public void createPetWithImageInvalid() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String requestBody = "{\"name\": \"Fluffy\", \"tag\": \"cat\", \"image\": \"unsupportedformat.txt\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 415);
    }

    @Test
    public void uploadImageHappyPath() {
        File file = getFile("jpegImage.jpeg");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 2;
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }
}