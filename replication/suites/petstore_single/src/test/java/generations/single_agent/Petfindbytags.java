package generations.single_agent;

import client.RestAssuredClient;
import io.restassured.response.Response;
import org.testng.Assert;
import org.testng.annotations.Test;

import java.util.Map;

public class Petfindbytags extends RestAssuredClient {

    @Test
    public void findPetsBySingleTag() {
        Map<String, Object> params = Map.of("tags", "cute");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void findPetsByMultipleTags() {
        Map<String, Object> params = Map.of("tags", "cute,fluffy");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void findPetsByEmptyTags() {
        Map<String, Object> params = Map.of("tags", "");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void findPetsByInvalidTags() {
        Map<String, Object> params = Map.of("tags", "!!!@@@###");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }

    @Test
    public void findPetsByTagsWithSpecialCharacters() {
        Map<String, Object> params = Map.of("tags", "cute,fluffy,123,abc-xyz");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void findPetsByTagsWithSpaces() {
        Map<String, Object> params = Map.of("tags", "cute, fluffy");
        Response response = get("/pet/findByTags", params, null);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/json"));
    }

    @Test
    public void findPetsByTagsWithXmlResponse() {
        Map<String, Object> params = Map.of("tags", "cute");
        Map<String, Object> headers = Map.of("Accept", "application/xml");
        Response response = get("/pet/findByTags", params, headers);
        Assert.assertEquals(response.getStatusCode(), 200);
        Assert.assertTrue(response.getContentType().contains("application/xml"));
    }

    @Test
    public void findPetsByTagsWithoutTagsParameter() {
        Response response = get("/pet/findByTags", null, null);
        Assert.assertEquals(response.getStatusCode(), 400);
    }
}