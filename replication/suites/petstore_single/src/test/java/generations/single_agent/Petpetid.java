package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Petpetid extends RestAssuredClient {

    // Test for GET /pet/{petId}
    @Test
    public void getPetByIdValidId() {
        int petId = 1; // Assuming this petId exists
        Response response = get("/pet/" + petId, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertNotNull(response.getBody().jsonPath().get("id"));
    }

    @Test
    public void getPetByIdInvalidId() {
        int petId = -1; // Invalid petId
        Response response = get("/pet/" + petId, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void getPetByIdNotFound() {
        int petId = 999999; // Assuming this petId does not exist
        Response response = get("/pet/" + petId, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }

    // Test for POST /pet/{petId}
    @Test
    public void updatePetWithFormValidData() {
        int petId = 1; // Assuming this petId exists
        Map<String, Object> formParams = Map.of("name", "UpdatedName", "status", "available");
        Response response = post("/pet/" + petId, null, null, formParams);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void updatePetWithFormInvalidId() {
        int petId = -1; // Invalid petId
        Map<String, Object> formParams = Map.of("name", "UpdatedName", "status", "available");
        Response response = post("/pet/" + petId, null, null, formParams);
        Assert.assertEquals(response.getStatusCode(), 405);
    }

    @Test
    public void updatePetWithFormNoData() {
        int petId = 1; // Assuming this petId exists
        Response response = post("/pet/" + petId, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 405);
    }

    // Test for DELETE /pet/{petId}
    @Test
    public void deletePetValidId() {
        int petId = 1; // Assuming this petId exists
        Response response = delete("/pet/" + petId, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 200);
    }

    @Test
    public void deletePetInvalidId() {
        int petId = -1; // Invalid petId
        Response response = delete("/pet/" + petId, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void deletePetNotFound() {
        int petId = 999999; // Assuming this petId does not exist
        Response response = delete("/pet/" + petId, null, null, null);
        Assert.assertEquals(response.getStatusCode(), 404);
    }
}