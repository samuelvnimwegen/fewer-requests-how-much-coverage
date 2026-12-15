package generations.multi_agent_chain;

import client.RestAssuredClient;
import io.restassured.http.ContentType;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;
import java.util.Map;


public class Petfindbystatus extends RestAssuredClient {

    @Test
    public void testFindByStatusAvailable() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "available");
        Response response = get("/pet/findByStatus", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testFindByStatusPending() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "pending");
        Response response = get("/pet/findByStatus", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testFindByStatusSold() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "sold");
        Response response = get("/pet/findByStatus", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testFindByStatusInvalid() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Map<String, Object> params = Map.of("status", "invalidStatus");
        Response response = get("/pet/findByStatus", params, headers);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testCreatePet() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"name\": \"Buddy\", \"status\": \"available\" }";
        Response response = post("/pet", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 201);
    }

    @Test
    public void testCreatePetMissingFields() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"name\": \"\" }"; // missing status
        Response response = post("/pet", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testUpdatePet() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"id\": 1, \"name\": \"Buddy\", \"status\": \"sold\" }";
        Response response = put("/pet/1", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void testUpdatePetInvalidData() {
        Map<String, Object> headers = Map.of("Content-Type", "application/json");
        String body = "{ \"id\": 1, \"name\": \"\", \"status\": \"available\" }"; // invalid name
        Response response = put("/pet/1", null, headers, body);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void testDeletePet() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/pet/1", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 204);
    }

    @Test
    public void testDeleteNonExistentPet() {
        Map<String, Object> headers = Map.of("Accept", "application/json");
        Response response = delete("/pet/9999", null, headers, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }
}