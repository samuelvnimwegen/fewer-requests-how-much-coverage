package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.io.File;
import java.util.Map;


public class Petpetiduploadimage extends RestAssuredClient {

    @Test
    public void createPetHappyPath() {
        Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/xml"
        );
        String requestBody = "{\"name\": \"Buddy\", \"status\": \"available\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void createPetWithInvalidStatus() {
        Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/xml"
        );
        String requestBody = "{\"name\": \"Buddy\", \"status\": \"invalid_status\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void createPetWithMissingName() {
        Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/xml"
        );
        String requestBody = "{\"name\": null, \"status\": \"available\"}";
        Response response = post("/pet", null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getPetByValidId() {
        int petId = 1; // Replace with a valid petId
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void getPetByNonexistentId() {
        int petId = 9999; // Replace with a nonexistent petId
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void deletePetWithValidId() {
        int petId = 1; // Replace with a valid petId
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = delete("/pet/" + petId, null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void deletePetWithNonexistentId() {
        int petId = 9999; // Replace with a nonexistent petId
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = delete("/pet/" + petId, null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void updatePetWithValidParameters() {
        int petId = 1; // Replace with a valid petId
        Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/json"
        );
        String requestBody = "{\"name\": \"Max\", \"status\": \"sold\"}";
        Response response = put("/pet/" + petId, null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void updatePetWithInvalidId() {
        int petId = 9999; // Replace with an invalid petId
        Map<String, Object> headers = Map.of(
            "Content-Type", "application/json",
            "Accept", "application/json"
        );
        String requestBody = "{\"name\": \"Max\", \"status\": \"sold\"}";
        Response response = put("/pet/" + petId, null, headers, requestBody);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void uploadImageHappyPath() {
        File file = getFile("jpegImage.jpeg");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 2; // Replace with a valid petId
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void uploadImageWithUnsupportedFormat() {
        File file = getFile("unsupportedformat.txt");
        Map<String, Object> headers = Map.of("Content-Type", "multipart/form-data");
        int petId = 2; // Replace with a valid petId
        Response response = post("/pet/" + petId + "/uploadImage", null, headers, file);
        Assert.assertEquals(response.getStatusCode(), 415);
    }

    @Test
    public void findPetsByValidStatus() {
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = get("/pet/findByStatus?status=available", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void findPetsByValidTags() {
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = get("/pet/findByTags?tags=cute", null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body
    }

    @Test
    public void findPetsByInvalidTags() {
        Map<String, Object> headers = Map.of(
            "Accept", "application/json"
        );
        Response response = get("/pet/findByTags?tags=invalid_tag", null, headers);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void getPetByIdWithXmlResponse() {
        int petId = 1; // Replace with a valid petId
        Map<String, Object> headers = Map.of(
            "Accept", "application/xml"
        );
        Response response = get("/pet/" + petId, null, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        // Additional assertions can be added to validate response body in XML format
    }
}