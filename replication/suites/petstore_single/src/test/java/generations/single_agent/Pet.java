package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Pet extends RestAssuredClient {

    @Test
    public void addPetWithValidData() {
        String petJson = "{\"id\": 1, \"name\": \"Buddy\", \"photoUrls\": [\"http://example.invalid/photo1\"], \"status\": \"available\"}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/pet", null, headers, petJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void addPetWithInvalidData() {
        String invalidPetJson = "{\"id\": \"invalid\", \"name\": \"Buddy\"}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = post("/pet", null, headers, invalidPetJson);
        Assert.assertEquals(response.getStatusCode(), 405);
    }

    @Test
    public void addPetWithXmlData() {
        String petXml = "<Pet><id>2</id><name>Max</name><photoUrls><photoUrl>http://example.invalid/photo2</photoUrl></photoUrls><status>pending</status></Pet>";
        Map<String, Object> headers = Map.of("Content-Type", "application/xml");
        Response response = post("/pet", null, headers, petXml);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updatePetWithValidData() {
        String petJson = "{\"id\": 1, \"name\": \"Buddy Updated\", \"photoUrls\": [\"http://example.invalid/photo1\"], \"status\": \"sold\"}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = put("/pet", null, headers, petJson);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updatePetWithNonExistentId() {
        String petJson = "{\"id\": 9999, \"name\": \"Ghost\", \"photoUrls\": [\"http://example.invalid/photoGhost\"], \"status\": \"available\"}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = put("/pet", null, headers, petJson);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    @Test
    public void updatePetWithInvalidData() {
        String invalidPetJson = "{\"id\": \"invalid\", \"name\": \"Buddy\"}";
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        Response response = put("/pet", null, headers, invalidPetJson);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void updatePetWithXmlData() {
        String petXml = "<Pet><id>2</id><name>Max Updated</name><photoUrls><photoUrl>http://example.invalid/photo2</photoUrl></photoUrls><status>sold</status></Pet>";
        Map<String, Object> headers = Map.of("Content-Type", "application/xml");
        Response response = put("/pet", null, headers, petXml);
        Assert.assertEquals(response.getStatusCode(), 200);
    }
}